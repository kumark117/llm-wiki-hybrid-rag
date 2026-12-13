"""Safe stale-vector cleanup (ING-008): retired index versions past retention are removed only when no query run or evaluation needs them."""
from __future__ import annotations

import datetime as dt
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.container import Deps
from app.db.base import utcnow
from app.db.models import ChunkRow, EmbeddingCache, EvaluationRun, IndexVersion, QueryRun, Repository, SourceFile
from app.domain.errors import Conflict, NotFound
from app.jobs.registry import handler
from app.jobs.runner import JobContext


async def plan_cleanup(deps: Deps, s: AsyncSession) -> dict[str, Any]:
    """What a cleanup would delete. The newest retired version of each repository is always kept for rollback."""
    cutoff = utcnow() - dt.timedelta(days=deps.config.namespace_retention_days)
    keep_for_rollback: set[str] = set()
    retired = list((await s.execute(select(IndexVersion).where(IndexVersion.status == "retired").order_by(IndexVersion.repository_id, IndexVersion.number.desc()))).scalars())
    seen: set[str] = set()
    for v in retired:
        if v.repository_id not in seen:
            keep_for_rollback.add(v.id)
            seen.add(v.repository_id)
    used_by_runs = set((await s.execute(select(QueryRun.index_version_id).where(QueryRun.index_version_id.is_not(None)))).scalars())
    used_by_evals = set((await s.execute(select(EvaluationRun.index_version_id).where(EvaluationRun.index_version_id.is_not(None)))).scalars())
    delete_versions, kept = [], []
    for v in retired + list((await s.execute(select(IndexVersion).where(IndexVersion.status.in_(["failed", "cancelled"])))).scalars()):
        created = v.created_at if v.created_at.tzinfo else v.created_at.replace(tzinfo=dt.UTC)
        reason = ("rollback target" if v.id in keep_for_rollback else "query runs refer to it" if v.id in used_by_runs
                  else "evaluation run refers to it" if v.id in used_by_evals else "within retention" if created > cutoff else "")
        (kept if reason else delete_versions).append({"id": v.id, "namespace": v.namespace, "number": v.number, "status": v.status, **({"kept_because": reason} if reason else {})})
    keep_ids = [v["id"] for v in delete_versions]
    n_chunks = (await s.execute(select(func.count()).select_from(ChunkRow).where(ChunkRow.index_version_id.in_(keep_ids)))).scalar() or 0 if keep_ids else 0
    live_hashes = set((await s.execute(select(ChunkRow.content_hash).where(ChunkRow.index_version_id.not_in(keep_ids) | ChunkRow.index_version_id.is_(None)))).scalars())
    orphan_cache = [h for h in (await s.execute(select(EmbeddingCache.content_hash))).scalars() if h not in live_hashes]
    return {"delete_versions": delete_versions, "kept": kept, "chunks_to_delete": n_chunks, "embedding_cache_rows_to_delete": len(orphan_cache), "_orphans": orphan_cache}


@handler("cleanup")
async def cleanup_handler(deps: Deps, ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
    """Delete what ``plan_cleanup`` listed (vector and keyword namespaces first, then rows)."""
    async with deps.sessions() as s:
        plan = await plan_cleanup(deps, s)
        for v in plan["delete_versions"]:
            await deps.vector.delete_namespace(v["namespace"])
            await deps.lexical.delete_namespace(v["namespace"])
            await s.execute(delete(ChunkRow).where(ChunkRow.index_version_id == v["id"]))
            await s.execute(delete(SourceFile).where(SourceFile.index_version_id == v["id"]))
            iv = await s.get(IndexVersion, v["id"])
            if iv:
                iv.status = "deleted"
        if plan["_orphans"]:
            await s.execute(delete(EmbeddingCache).where(EmbeddingCache.content_hash.in_(plan["_orphans"])))
        await s.commit()
    return {"deleted_versions": len(plan["delete_versions"]), "deleted_chunks": plan["chunks_to_delete"], "deleted_embeddings": plan["embedding_cache_rows_to_delete"]}


async def rollback(deps: Deps, s: AsyncSession, repository_id: str, index_version_id: str) -> None:
    """Make a retained retired version active again (rollback). It must still have its vectors."""
    repo = await s.get(Repository, repository_id)
    target = await s.get(IndexVersion, index_version_id)
    if repo is None or target is None or target.repository_id != repository_id:
        raise NotFound("Index version not found")
    if target.status != "retired" or await deps.vector.count(target.namespace) == 0:
        raise Conflict("Only a retained, retired index version can be restored")
    from sqlalchemy import update  # noqa: PLC0415

    await s.execute(update(IndexVersion).where(IndexVersion.repository_id == repository_id, IndexVersion.status == "active").values(status="retired"))
    target.status, target.activated_at = "active", utcnow()
    repo.active_index_version_id = target.id
