"""Result cache (CACHE-001..008). Key = SHA-256 of every input that can change the answer; states: hit, miss, bypass, expired, invalidated."""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
from typing import Any

from sqlalchemy import delete, select

from app.config import RuntimeConfig
from app.container import Deps
from app.db.base import utcnow
from app.db.models import CacheEntry, ContextManifestRow, QuerySource
from app.domain.text import sha256
from app.rag.state import QState

log = logging.getLogger("app.rag")
KEY_FIELDS = ["normalized_query", "history_hash", "role_scope", "retrieval_mode", "lexical", "repo_index_version", "wiki_revision", "config_fingerprint",
              "prompt_version", "generation_model", "effort"]
LOOKUP_FIELDS = ["normalized_query", "history_hash", "role_scope", "retrieval_mode"]


def cache_key(fields: dict[str, Any]) -> tuple[str, str]:
    """(full key, lookup key). The lookup key leaves out versions and configuration, so a version change reads as ``invalidated``."""
    full = sha256(json.dumps({k: fields[k] for k in KEY_FIELDS}, sort_keys=True, default=str))
    lookup = sha256(json.dumps({k: fields[k] for k in LOOKUP_FIELDS}, sort_keys=True, default=str))
    return full, lookup


def key_fields(state: QState, cfg: RuntimeConfig, prompt_version: str) -> dict[str, Any]:
    qctx, hist = state["qctx"], state.get("history") or []
    return {"normalized_query": state["standalone"].lower(), "history_hash": sha256(json.dumps(hist, sort_keys=True)) if hist else "",
            "role_scope": state["options"].extra.get("role", "user"), "retrieval_mode": state["mode"], "lexical": cfg.lexical,
            "repo_index_version": qctx.index_version_id, "wiki_revision": qctx.wiki_revision, "config_fingerprint": cfg.fingerprint(),
            "prompt_version": prompt_version, "generation_model": cfg.answer_model, "effort": cfg.effort}


def _enabled(state: QState) -> bool:
    return bool(state["cfg"].cache_enabled and state["options"].use_cache)


async def lookup(deps: Deps, state: QState) -> dict[str, Any]:
    """Return ``cache_status`` and, on a hit, the stored result. A broken cache never fails a query (it is bypassed with a warning)."""
    from app.context.promptstore import load_prompt  # noqa: PLC0415

    if not _enabled(state):
        return {"cache_status": "bypass", "cached": None}
    cfg = state["cfg"]
    full, lk = cache_key(key_fields(state, cfg, f"answer@{load_prompt('answer').version}"))
    try:
        raw = await deps.cache.get(full)
        if raw is None:  # single-flight: if another identical request is working, wait briefly for its result
            if not await deps.cache.lock(full, 30):
                for _ in range(30):
                    await asyncio.sleep(0.1)
                    if (raw := await deps.cache.get(full)) is not None:
                        break
    except Exception as exc:  # noqa: BLE001 - Redis down: bypass
        log.warning("cache unavailable", extra={"x_error": type(exc).__name__})
        return {"cache_status": "bypass", "cached": None, "warnings": ["Cache unavailable; answered without it"]}
    if raw is not None:
        return {"cache_status": "hit", "cached": json.loads(raw)}
    async with deps.sessions() as s:
        row = await s.get(CacheEntry, full)
        if row is not None:
            status = "expired"
        else:
            status = "invalidated" if (await s.execute(select(CacheEntry).where(CacheEntry.lookup_key == lk))).first() else "miss"
    return {"cache_status": status, "cached": None}


async def store(deps: Deps, state: QState, status: str, warnings: list[str], answer: str, citations: list[dict[str, Any]]) -> None:
    """Cache a completed, non-degraded answer. Partial, abstained, failed and fallback-reranker runs are never cached."""
    from app.context.promptstore import load_prompt  # noqa: PLC0415

    if not _enabled(state):
        return
    cfg = state["cfg"]
    full, lk = cache_key(key_fields(state, cfg, f"answer@{load_prompt('answer').version}"))
    degraded = status != "ok" or state.get("used_fallback") or any("failed" in w or "timed out" in w or "partial" in w for w in warnings)
    try:
        if degraded:
            await deps.cache.unlock(full)
            return
        asm, repo, wiki = state["assembly"], state["repo"], state["wiki"]
        value = {"answer": answer, "status": status, "citations": citations, "warnings": warnings, "mode": state["mode"], "standalone_question": state["standalone"],
                 "source_run_id": state["run_id"], "retrieval": {"repository": {"status": repo.status, "hits": len(repo.hits), "ms": 0},
                                                                 "wiki": {"status": wiki.status, "hits": len(wiki.hits), "ms": 0, "picked": wiki.picked_slugs},
                                                                 "included": len(asm.included), "evidence_tokens": asm.evidence_used},
                 "sources": [{"n": i, "ref": c.source_uri, "title": c.title, "source_type": c.source_type, "via": c.via, "chunk_id": c.chunk_id,
                              "wiki_slug": c.wiki_slug} for i, c in enumerate(asm.included)], "nearest_sources": [], "ranked": [], "timings": {}}
        await deps.cache.set(full, json.dumps(value, default=str), cfg.cache_ttl_seconds)
        await deps.cache.unlock(full)
        async with deps.sessions() as s:
            await s.execute(delete(CacheEntry).where(CacheEntry.full_key == full))
            s.add(CacheEntry(full_key=full, lookup_key=lk, expires_at=utcnow() + dt.timedelta(seconds=cfg.cache_ttl_seconds)))
            await s.commit()
    except Exception as exc:  # noqa: BLE001
        log.warning("cache store failed", extra={"x_error": type(exc).__name__})


async def record_hit(deps: Deps, state: QState) -> None:
    """A hit is still a run: copy the source run's evidence and manifest so the thread, inspector and evaluation stay complete."""
    from sqlalchemy import update  # noqa: PLC0415

    from app.db.models import QueryRun  # noqa: PLC0415

    cached, rid = state["cached"], state["run_id"]
    assert cached is not None
    async with deps.sessions() as s:
        for src in (await s.execute(select(QuerySource).where(QuerySource.run_id == cached["source_run_id"]))).scalars():
            s.add(QuerySource(run_id=rid, chunk_id=src.chunk_id, source_type=src.source_type, ref=src.ref, cited=src.cited, position=src.position, text=src.text))
        m = await s.get(ContextManifestRow, cached["source_run_id"])
        if m is not None:
            s.add(ContextManifestRow(run_id=rid, manifest={**m.manifest, "run_id": rid, "served_from_cache_of": cached["source_run_id"]}))
        await s.execute(update(QueryRun).where(QueryRun.id == rid).values(
            answer=cached["answer"], status=cached["status"], standalone_question=state["standalone"], retrieval_mode=state["mode"],
            config_fingerprint=state["cfg"].fingerprint(), index_version_id=state["qctx"].index_version_id, wiki_revision=state["qctx"].wiki_revision,
            model=state["cfg"].answer_model, cache_status="hit", warnings=cached.get("warnings", [])))
        await s.commit()
