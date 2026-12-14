"""Rebuild in-memory vector/keyword indexes from PostgreSQL after a restart (demo mode with fake stores).

The in-process keyword index is always rebuilt (local, no provider call). Vectors are re-upserted only when the vector store's count
differs; with real Pinecone the counts normally match. Vectors come from the embedding cache, so no provider call is made unless one is missing.
"""
from __future__ import annotations

import logging

from sqlalchemy import select

from app.container import Deps
from app.db.models import ChunkRow, IndexVersion
from app.ingestion.pipeline import embed_with_cache

log = logging.getLogger("app.ingestion")


async def restore_indexes(deps: Deps) -> int:
    """Re-upsert chunks of every active repository version and every indexed Wiki version. Returns namespaces restored."""
    restored = 0
    async with deps.sessions() as s:
        namespaces: dict[str, list[ChunkRow]] = {}
        for iv in (await s.execute(select(IndexVersion).where(IndexVersion.status == "active"))).scalars():
            namespaces[iv.namespace] = list((await s.execute(select(ChunkRow).where(ChunkRow.index_version_id == iv.id))).scalars())
        for r in (await s.execute(select(ChunkRow).where(ChunkRow.corpus == "wiki"))).scalars():
            namespaces.setdefault(r.namespace, []).append(r)
        for ns, rows in namespaces.items():
            await deps.lexical.index(ns, [(r.id, r.header + "\n" + r.text) for r in rows])
            if await deps.vector.count(ns) == len(rows):
                continue
            vecs, _, _ = await embed_with_cache(deps, s, [(r.content_hash, r.header + "\n" + r.text) for r in rows])
            await deps.vector.upsert(ns, [(r.id, vecs[r.content_hash], {"path": r.path, "corpus": r.corpus}) for r in rows])
            restored += 1
        await s.commit()
    return restored
