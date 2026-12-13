"""Phase 2 of publishing: chunk, secret scan, golden check, embed, upsert, then activate the version in one transaction (§7.2.1)."""
from __future__ import annotations

import time
from typing import Any

from sqlalchemy import select

from app.container import Deps
from app.db.models import ChunkRow, WikiDocument, WikiDocumentVersion, WikiIndexRecord, WikiLink, WikiSpace
from app.domain.text import sha256
from app.domain.tokens import count_tokens
from app.ingestion.chunker import chunk_text
from app.ingestion.golden import load_guard
from app.ingestion.pipeline import embed_with_cache
from app.ingestion.secrets import redact_text
from app.jobs.registry import handler
from app.jobs.runner import JobContext
from app.wiki.audit import audit, audit_separate
from app.wiki.links import parse_links
from app.wiki.summary import extract_summary


def wiki_namespace(wiki_id: str) -> str:
    """One namespace per Wiki; version ids live in vector metadata and are checked against PostgreSQL at query time."""
    return f"wiki-{wiki_id[:8]}"


@handler("wiki_index")
async def wiki_index_handler(deps: Deps, ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
    """Job entry point."""
    return await index_version(deps, payload["version_id"], job_id=ctx.job_id)


async def index_version(deps: Deps, version_id: str, *, job_id: str | None = None, actor: str = "worker") -> dict[str, Any]:
    """Index one published version. On failure the previous version stays live (WIKI-011)."""
    t0 = time.perf_counter()
    async with deps.sessions() as s:
        ver = await s.get(WikiDocumentVersion, version_id)
        if ver is None:
            return {"status": "failed", "error": "version not found"}
        doc = await s.get(WikiDocument, ver.document_id)
        assert doc is not None
        sp = await s.get(WikiSpace, doc.wiki_id)
        assert sp is not None
        slug, title, content, number, wiki_id, doc_id = doc.slug, ver.title, ver.content, ver.number, doc.wiki_id, doc.id
        skip_reason = ""
        if ver.state != "published":
            skip_reason = "version is not published"
        elif doc.status == "archived":
            skip_reason = "page is archived"
        elif doc.indexed_version_id and (cur := await s.get(WikiDocumentVersion, doc.indexed_version_id)) and cur.number > number:
            skip_reason = "a newer version is already live"
        if skip_reason:
            audit(s, deps, "activate_version", f"Skipped indexing `{slug}` version {number}: {skip_reason}", wiki_id=wiki_id, document_id=doc_id,
                  version_id=version_id, process="worker", status="skipped", job_id=job_id)
            await s.commit()
            return {"status": "succeeded", "skipped": skip_reason}
    namespace = wiki_namespace(wiki_id)
    try:
        async with deps.sessions() as s:
            guard = await load_guard(s, deps.settings.golden_dir)
            raw = chunk_text(slug, content, "markdown")
            audit(s, deps, "chunk", f"Split `{slug}` into {len(raw)} chunks at headings", wiki_id=wiki_id, document_id=doc_id, version_id=version_id,
                  process="worker", job_id=job_id, details={"chunks": len(raw)})
            kept: list[tuple[str, str, str, int, int]] = []  # (title, header, text, line_start, line_end)
            redacted = skipped = golden = 0
            rules: dict[str, int] = {}
            for rc in raw:
                clean, findings, skip = redact_text(rc.text)
                for f in findings:
                    rules[f.rule] = rules.get(f.rule, 0) + 1
                if skip:
                    skipped += 1
                    continue
                redacted += 1 if findings else 0
                if guard.contains_golden(clean):
                    golden += 1
                    continue
                kept.append((rc.title, f"wiki: {slug} | {title} | {rc.title}", clean, rc.line_start, rc.line_end))
            audit(s, deps, "scan", f"Secret and golden-answer scan: {redacted} chunks redacted, {skipped} dropped, {golden} golden", wiki_id=wiki_id,
                  document_id=doc_id, version_id=version_id, process="worker", job_id=job_id,
                  details={"redacted": redacted, "dropped": skipped, "golden_blocked": golden, "rules": rules})
            rows = [ChunkRow(id=sha256(f"{version_id}|{i}|{h}")[:32], corpus="wiki", namespace=namespace, wiki_version_id=version_id, path=slug,
                             title=t, header=h, text=x, line_start=a, line_end=b, content_hash=sha256(h + "\n" + x), language="markdown",
                             tokens=count_tokens(x)) for i, (t, h, x, a, b) in enumerate(kept)]
            for r in rows:
                if await s.get(ChunkRow, r.id) is None:
                    s.add(r)
            await s.flush()
            vecs, generated, reused = await embed_with_cache(deps, s, [(r.content_hash, r.header + "\n" + r.text) for r in rows])
            audit(s, deps, "embed", f"Embedded {len(rows)} chunks; {reused} reused from cache", wiki_id=wiki_id, document_id=doc_id,
                  version_id=version_id, process="worker", job_id=job_id, model=deps.embedder.model,
                  details={"chunks": len(rows), "generated": generated, "reused": reused})
            await deps.vector.upsert(namespace, [(r.id, vecs[r.content_hash], {"corpus": "wiki", "version_id": version_id, "slug": slug}) for r in rows])
            await deps.lexical.index(namespace, [(r.id, r.header + "\n" + r.text) for r in rows])
            audit(s, deps, "upsert", f"Wrote {len(rows)} vectors to namespace `{namespace}`", wiki_id=wiki_id, document_id=doc_id,
                  version_id=version_id, process="worker", job_id=job_id, details={"namespace": namespace, "vectors": len(rows)})
            await s.commit()
        async with deps.sessions() as s:  # activation: pointer, revision, links, record, audit in ONE transaction
            doc = await s.get(WikiDocument, doc_id)
            sp = await s.get(WikiSpace, wiki_id)
            assert doc is not None and sp is not None
            links = parse_links(content)
            by_slug = {d.slug: d for d in (await s.execute(select(WikiDocument).where(WikiDocument.wiki_id == wiki_id))).scalars()}
            for ln in links:
                tgt = by_slug.get(ln.slug)
                s.add(WikiLink(from_version_id=version_id, from_document_id=doc_id, to_document_id=tgt.id if tgt else None, to_slug=ln.slug, label=ln.label))
            if links:
                resolved = sum(1 for ln in links if ln.slug in by_slug and by_slug[ln.slug].status == "active")
                audit(s, deps, "links", f"Found {len(links)} links in `{slug}`; {resolved} point to live pages", wiki_id=wiki_id, document_id=doc_id,
                      version_id=version_id, process="worker", job_id=job_id, details={"links": len(links), "resolved": resolved,
                                                                                   "targets": [ln.slug for ln in links][:30]})
            doc.indexed_version_id, doc.title, doc.summary, doc.stale = version_id, title, extract_summary(content), False
            sp.wiki_revision += 1
            s.add(WikiIndexRecord(version_id=version_id, job_id=job_id, status="ok", chunk_count=len(rows), embedding_model=deps.embedder.model, namespace=namespace))
            audit(s, deps, "activate_version", f"`{slug}` version {number} is now searchable", wiki_id=wiki_id, document_id=doc_id, version_id=version_id,
                  process="worker", job_id=job_id, duration_ms=int((time.perf_counter() - t0) * 1000), details={"wiki_revision": sp.wiki_revision, "chunks": len(rows)})
            await s.commit()
    except Exception as exc:
        await audit_separate(deps, "activate_version", f"Indexing `{slug}` version {number} failed; the previous version stays live", wiki_id=wiki_id,
                             document_id=doc_id, version_id=version_id, process="worker", status="failed", job_id=job_id,
                             details={"error": type(exc).__name__})
        async with deps.sessions() as s:
            s.add(WikiIndexRecord(version_id=version_id, job_id=job_id, status="failed", error=type(exc).__name__, namespace=namespace))
            await s.commit()
        raise
    if deps.config.rule_lint:  # rule checks run after each publish batch (free); only one lint at a time
        from app.wiki.upkeep import queue_lint  # noqa: PLC0415

        await queue_lint(deps, "rule")
    return {"status": "succeeded", "chunks": len(rows), "slug": slug}
