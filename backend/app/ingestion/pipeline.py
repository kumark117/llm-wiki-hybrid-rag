"""Repository ingestion (workflow 1): scan -> chunk -> secret scan -> embed (cached) -> upsert to a NEW namespace -> verify -> activate."""
from __future__ import annotations

import asyncio
import logging
from collections import Counter
from dataclasses import dataclass
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.container import Deps
from app.db.base import utcnow
from app.db.models import ChunkRow, EmbeddingCache, IndexVersion, Repository, SourceFile
from app.domain.errors import Conflict, NotFound
from app.domain.pricing import embedding_usd
from app.domain.text import sha256
from app.domain.tokens import count_tokens
from app.ingestion.chunker import chunk_text, make_header
from app.ingestion.golden import GoldenGuard, load_guard
from app.ingestion.scanner import Profile, ScanResult, check_root_allowed, scan
from app.ingestion.secrets import redact_text
from app.jobs.registry import handler
from app.jobs.runner import JobCancelled, JobContext

log = logging.getLogger("app.ingestion")
EMBED_BATCH = 64
UPSERT_BATCH = 100
_repo_locks: dict[str, asyncio.Lock] = {}


@dataclass
class Prepared:
    """A chunk ready to store: text is already redacted."""

    path: str
    language: str
    title: str
    header: str
    text: str
    line_start: int
    line_end: int
    content_hash: str  # hash of header + text (what is embedded)


def chunk_id_for(namespace: str, p: Prepared) -> str:
    """Deterministic chunk id (ING-004): same inputs, same id."""
    return sha256(f"{namespace}|{p.path}|{p.line_start}|{p.content_hash}")[:32]


def prepare_file(repo_name: str, path: str, text: str, language: str, guard: GoldenGuard) -> tuple[list[Prepared], list[dict[str, Any]]]:
    """Chunk one file, redact secrets and drop golden text. Returns (chunks, skip/finding records without values)."""
    out: list[Prepared] = []
    notes: list[dict[str, Any]] = []
    for rc in chunk_text(path, text, language):
        clean, findings, skip = redact_text(rc.text)
        for f in findings:
            notes.append({"path": path, "line": rc.line_start + f.line - 1, "rule": f.rule, "action": "skipped_chunk" if skip else "redacted"})
        if skip:
            continue
        if guard.contains_golden(clean):
            notes.append({"path": path, "line": rc.line_start, "rule": "golden_answer", "action": "skipped_chunk"})
            continue
        header = make_header(repo_name, path, rc.title)
        out.append(Prepared(path, language, rc.title, header, clean, rc.line_start, rc.line_end, sha256(header + "\n" + clean)))
    return out, notes


async def embed_with_cache(deps: Deps, s: AsyncSession, items: list[tuple[str, str]], ctx: JobContext | None = None) -> tuple[dict[str, list[float]], int, int]:
    """Embed (content_hash, text) pairs, reusing PostgreSQL-cached vectors (ING-007).

    Returns (vectors by hash, embeddings generated, cache hits).
    """
    model, dim = deps.embedder.model, deps.embedder.dimension
    unique = dict(items)
    cached = {r.content_hash: r.vector for r in (await s.execute(select(EmbeddingCache).where(
        EmbeddingCache.content_hash.in_(list(unique)), EmbeddingCache.model == model, EmbeddingCache.dimension == dim))).scalars()} if unique else {}
    todo = [(h, t) for h, t in unique.items() if h not in cached]
    for i in range(0, len(todo), EMBED_BATCH):
        if ctx:
            await ctx.check_cancel()
        batch = todo[i:i + EMBED_BATCH]
        vecs = await deps.embedder.embed([t for _, t in batch], kind="document")
        for (h, _), v in zip(batch, vecs, strict=True):
            cached[h] = v
            s.add(EmbeddingCache(content_hash=h, model=model, dimension=dim, vector=v))
        await s.flush()
    return cached, len(todo), len(unique) - len(todo)


async def _previous_keys(s: AsyncSession, version_id: str | None) -> set[tuple[str, str]]:
    if not version_id:
        return set()
    rows = await s.execute(select(ChunkRow.path, ChunkRow.content_hash).where(ChunkRow.index_version_id == version_id))
    return {(p, h) for p, h in rows.all()}


@handler("ingestion")
async def ingestion_handler(deps: Deps, ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
    """Job entry point for a full run or a dry run (``payload['dry_run']``)."""
    return await run_ingestion(deps, ctx, payload["repository_id"], dry_run=bool(payload.get("dry_run")))


@handler("ingestion_preview")
async def preview_handler(deps: Deps, ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
    """Dry run queued as a job (POST /ingestion/preview)."""
    return await run_ingestion(deps, ctx, payload["repository_id"], dry_run=True)


async def run_ingestion(deps: Deps, ctx: JobContext, repository_id: str, *, dry_run: bool = False) -> dict[str, Any]:
    """Run ingestion for one repository. A failed run leaves the active index untouched (ING-004, T-ING-03)."""
    lock = _repo_locks.setdefault(repository_id, asyncio.Lock())
    if lock.locked():
        raise Conflict("An ingestion is already running for this repository")
    async with lock:
        return await _run(deps, ctx, repository_id, dry_run)


async def _run(deps: Deps, ctx: JobContext, repository_id: str, dry_run: bool) -> dict[str, Any]:
    cfg = deps.config
    async with deps.sessions() as s:
        repo = await s.get(Repository, repository_id)
        if repo is None:
            raise NotFound("Repository not found")
        repo_name, root_path, prof, active_id = repo.name, repo.root_path, dict(repo.profile), repo.active_index_version_id
        guard = await load_guard(s, deps.settings.golden_dir)
    root = check_root_allowed(root_path, deps.settings.repository_root)
    profile = Profile.from_dict(prof, max_files=cfg.max_files, max_file_bytes=cfg.max_file_bytes, golden_dir=deps.settings.golden_dir)

    await ctx.progress(0.05, "scan", "Scanning files")
    async with deps.tracer.span("ingestion.scan", "ingestion"):
        sc: ScanResult = await asyncio.to_thread(scan, root, profile)
    skipped = Counter(r for _, r in sc.skipped)
    prepared: list[Prepared] = []
    failed_files: list[dict[str, str]] = []
    notes: list[dict[str, Any]] = []
    file_hashes: dict[str, tuple[str, str]] = {}
    await ctx.progress(0.15, "chunk", f"Chunking {len(sc.files)} files")
    for f in sc.files:
        if guard.is_golden_path(f.path):
            skipped["golden_path"] += 1
            continue
        try:  # per-file isolation (ING-010)
            text = await asyncio.to_thread(f.abs_path.read_text, "utf-8", "replace")
            chunks, n = await asyncio.to_thread(prepare_file, repo_name, f.path, text, f.language, guard)
            if guard.contains_golden(text) and not chunks:
                skipped["golden_content"] += 1
            prepared += chunks
            notes += n
            file_hashes[f.path] = (sha256(text), f.language)
        except Exception as exc:  # noqa: BLE001
            failed_files.append({"path": f.path, "error": type(exc).__name__})
    secret_summary = dict(Counter(n["rule"] for n in notes))
    await ctx.progress(0.3, "secret_scan", "Secret scan finished", findings=secret_summary, locations=notes[:200])

    async with deps.sessions() as s:
        prev = await _previous_keys(s, active_id)
    new_keys = {(p.path, p.content_hash) for p in prepared}
    prev_paths = {p for p, _ in prev}
    unchanged = len(new_keys & prev)
    changed = len({p for p, h in new_keys - prev if p in prev_paths})
    added = len(new_keys - prev) - changed
    removed = len(prev - new_keys)
    report = {"files_scanned": len(sc.files) + len(sc.skipped), "files_eligible": len(sc.files), "files_skipped": len(sc.skipped),
              "skipped_by_reason": dict(skipped), "files_failed": len(failed_files), "failed": failed_files,
              "chunks_total": len(prepared), "chunks_added": added, "chunks_changed": changed, "chunks_removed": removed,
              "chunks_unchanged": unchanged, "secret_findings": secret_summary}
    if dry_run:  # estimate = only the chunks that are not already cached
        async with deps.sessions() as s:
            known = {r for r in (await s.execute(select(EmbeddingCache.content_hash).where(EmbeddingCache.model == deps.embedder.model,
                                                                                         EmbeddingCache.dimension == deps.embedder.dimension))).scalars()}
        new_tokens = sum(count_tokens(p.header + "\n" + p.text) for p in {q.content_hash: q for q in prepared if q.content_hash not in known}.values())
        report["embedding_tokens_estimate"], report["embedding_usd_estimate"] = new_tokens, round(embedding_usd(new_tokens), 5)
        await ctx.progress(1.0, "dry_run", "Dry run complete: nothing was written to any index", **{k: v for k, v in report.items() if k != "failed"})
        return {**report, "dry_run": True, "status": "succeeded"}

    namespace = ""
    version_id = ""
    try:
        async with deps.sessions() as s:
            number = ((await s.execute(select(func.max(IndexVersion.number)).where(IndexVersion.repository_id == repository_id))).scalar() or 0) + 1
            namespace = f"repo-{repository_id[:8]}-v{number}"
            iv = IndexVersion(repository_id=repository_id, number=number, namespace=namespace, status="building",
                              embedding_model=deps.embedder.model)
            s.add(iv)
            await s.flush()
            version_id = iv.id
            for path, (h, lang) in file_hashes.items():
                s.add(SourceFile(index_version_id=version_id, path=path, content_hash=h, language=lang))
            for path, reason in sc.skipped:
                s.add(SourceFile(index_version_id=version_id, path=path, content_hash="", status="skipped", reason=reason))
            for ff in failed_files:
                s.add(SourceFile(index_version_id=version_id, path=ff["path"], content_hash="", status="failed", reason=ff["error"]))
            rows = [ChunkRow(id=chunk_id_for(namespace, p), corpus="repo", namespace=namespace, index_version_id=version_id,
                             path=p.path, title=p.title, header=p.header, text=p.text, line_start=p.line_start, line_end=p.line_end,
                             content_hash=p.content_hash, language=p.language, tokens=count_tokens(p.text)) for p in prepared]
            by_id = {r.id: r for r in rows}
            s.add_all(by_id.values())
            await s.commit()
        await ctx.progress(0.4, "embed", f"Embedding {len(prepared)} chunks (cached vectors are reused)")
        async with deps.sessions() as s:
            async with deps.tracer.span("ingestion.embed", "ingestion", chunks=len(prepared)):
                vecs, generated, reused = await embed_with_cache(deps, s, [(p.content_hash, p.header + "\n" + p.text) for p in prepared], ctx)
            await s.commit()
        await ctx.progress(0.7, "upsert", "Writing vectors to the new namespace")
        items = [(cid, vecs[by_id[cid].content_hash], {"path": r.path, "language": r.language, "corpus": "repo"}) for cid, r in by_id.items()]
        for i in range(0, len(items), UPSERT_BATCH):
            await ctx.check_cancel()
            await deps.vector.upsert(namespace, items[i:i + UPSERT_BATCH])
        await deps.lexical.index(namespace, [(cid, r.header + "\n" + r.text) for cid, r in by_id.items()])
        await ctx.progress(0.9, "verify", "Verifying counts")
        n_vec = await deps.vector.count(namespace)
        if n_vec != len(by_id):
            raise RuntimeError(f"verification failed: {n_vec} vectors for {len(by_id)} chunks")
        async with deps.sessions() as s:  # activation moves the pointer in one transaction
            await s.execute(update(IndexVersion).where(IndexVersion.repository_id == repository_id, IndexVersion.status == "active")
                            .values(status="retired"))
            iv2 = await s.get(IndexVersion, version_id)
            repo2 = await s.get(Repository, repository_id)
            assert iv2 is not None and repo2 is not None
            iv2.status, iv2.activated_at = "active", utcnow()
            iv2.counts = {**report, "embeddings_generated": generated, "embeddings_reused": reused}
            repo2.active_index_version_id = version_id
            await s.commit()
    except BaseException as exc:
        await _cleanup_failed(deps, version_id, namespace, "cancelled" if isinstance(exc, JobCancelled) else "failed")
        raise
    await ctx.progress(1.0, "activate", f"Index version {number} is active", namespace=namespace)
    from app.ingestion.hooks import run_activation_hooks  # noqa: PLC0415

    await run_activation_hooks(deps, repository_id, version_id)
    status = "partially_succeeded" if failed_files else "succeeded"
    return {**report, "namespace": namespace, "index_version_id": version_id, "embeddings_generated": generated,
            "embeddings_reused": reused, "status": status}


async def _cleanup_failed(deps: Deps, version_id: str, namespace: str, status: str) -> None:
    """Remove everything a failed or cancelled run created. The active index is untouched."""
    if not version_id:
        return
    try:
        await deps.vector.delete_namespace(namespace)
        await deps.lexical.delete_namespace(namespace)
    except Exception as exc:  # noqa: BLE001
        log.warning("namespace cleanup failed", extra={"x_namespace": namespace, "x_error": repr(exc)})
    async with deps.sessions() as s:
        await s.execute(delete(ChunkRow).where(ChunkRow.index_version_id == version_id))
        await s.execute(update(IndexVersion).where(IndexVersion.id == version_id).values(status=status))
        await s.commit()
