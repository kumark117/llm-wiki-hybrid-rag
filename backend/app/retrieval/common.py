"""Shared retrieval plumbing: query context (pinned index/Wiki view), shared query vector, chunk hydration, rank fusion.

CONTEXT-ENG blocks on the public functions below are required by tests/test_context_register.py.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.container import Deps
from app.db.models import ChunkRow, IndexVersion, Repository, WikiDocument, WikiDocumentVersion, WikiSpace
from app.domain.models import Candidate
from app.wiki.summary import extract_summary


@dataclass
class LiveDoc:
    """A Wiki page as seen by a query: the live version, or the version pinned by a snapshot."""

    document_id: str
    slug: str
    title: str
    summary: str
    version_id: str
    version_number: int
    doc_type: str


@dataclass
class QueryContext:
    """Everything a query is pinned to at its start, so a publish mid-query changes nothing."""

    index_version_id: str | None = None
    repo_namespace: str | None = None
    repository_id: str | None = None
    wiki_id: str | None = None
    wiki_namespace: str | None = None
    wiki_revision: int = 0
    live: dict[str, LiveDoc] = field(default_factory=dict)  # by document id


async def resolve_context(deps: Deps, s: AsyncSession, *, index_version_id: str | None = None,
                          snapshot: list[dict[str, str]] | None = None) -> QueryContext:
    """Resolve the active repository index and the live (or snapshot-pinned) Wiki pages.

    CONTEXT-ENG: CE-04 (separate corpora with provenance)
    Enters the window : nothing directly; fixes which index version and which Wiki versions agents may read
    Kept out          : drafts, archived pages, any Wiki version not live (or not in the pinned snapshot)
    Why               : a draft or a superseded page must never reach an answer
    Fails how         : a missing page -> compare QueryContext.live with documents.indexed_version_id
    Evidence          : tests/test_m13_query.py::test_drafts_and_archived_pages_are_never_retrieved
    Settings          : none
    """
    q = QueryContext()
    if index_version_id:
        iv = await s.get(IndexVersion, index_version_id)
    else:
        iv = (await s.execute(select(IndexVersion).where(IndexVersion.status == "active").order_by(IndexVersion.activated_at.desc()))).scalars().first()
    if iv is not None:
        q.index_version_id, q.repo_namespace, q.repository_id = iv.id, iv.namespace, iv.repository_id
    sp = (await s.execute(select(WikiSpace).order_by(WikiSpace.created_at))).scalars().first()
    if sp is None:
        return q
    q.wiki_id, q.wiki_namespace, q.wiki_revision = sp.id, f"wiki-{sp.id[:8]}", sp.wiki_revision
    if snapshot is not None:
        pairs = [(e["document_id"], e["version_id"]) for e in snapshot]
    else:
        pairs = [(d.id, d.indexed_version_id) for d in (await s.execute(select(WikiDocument).where(
            WikiDocument.wiki_id == sp.id, WikiDocument.status == "active", WikiDocument.indexed_version_id.is_not(None)))).scalars()
            if d.indexed_version_id]
    for doc_id, vid in pairs:
        d, v = await s.get(WikiDocument, doc_id), await s.get(WikiDocumentVersion, vid)
        if d is None or v is None:
            continue
        summary = extract_summary(v.content) if snapshot is not None else d.summary
        q.live[doc_id] = LiveDoc(doc_id, d.slug, v.title, summary, vid, v.number, d.doc_type)
    return q


class SharedQueryVector:
    """Embeds the query once; both agents await the same result (one query embedding, D5)."""

    def __init__(self, deps: Deps, query: str) -> None:
        self._deps, self._query = deps, query
        self._task: asyncio.Task[list[float]] | None = None

    async def get(self) -> list[float]:
        """The query embedding (raises the provider error to each caller)."""
        if self._task is None:
            self._task = asyncio.ensure_future(self._embed())
        return await asyncio.shield(self._task)

    async def _embed(self) -> list[float]:
        return (await self._deps.embedder.embed([self._query], kind="query"))[0]


def rrf(lists: list[list[str]], k: int = 60) -> list[tuple[str, float]]:
    """Reciprocal-rank fusion of ranked id lists (CE-05). Never adds raw scores.

    CONTEXT-ENG: CE-05 (rank-based fusion, k=60)
    Enters the window : nothing directly; orders each agent's pool
    Kept out          : raw dense/keyword scores (they are on incomparable scales)
    Why               : adding cosine similarity to a full-text rank would let one scale dominate
    Fails how         : a surprising order -> compare dense_rank/keyword_rank in the manifest
    Evidence          : tests/test_m13_query.py::test_rrf_is_rank_based
    Settings          : rrf_k
    """
    score: dict[str, float] = {}
    for lst in lists:
        for rank, id_ in enumerate(lst, 1):
            score[id_] = score.get(id_, 0.0) + 1.0 / (k + rank)
    return sorted(score.items(), key=lambda x: (-x[1], x[0]))


async def hydrate(s: AsyncSession, ids: list[str], *, dense: dict[str, int], keyword: dict[str, int], via: str = "search",
                  live: dict[str, LiveDoc] | None = None) -> list[Candidate]:
    """Load chunk rows (text stays in PostgreSQL, never in Pinecone) as candidates, in the given order.

    CONTEXT-ENG: CE-04 (provenance on every candidate)
    Enters the window : nothing directly; builds the candidate objects with source type, version and ranks
    Kept out          : ids with no chunk row (stale vectors)
    Why               : every passage must carry where it came from
    Fails how         : a missing id -> vector store and chunks table disagree; re-run verification
    Evidence          : tests/test_m13_query.py
    Settings          : none
    """
    if not ids:
        return []
    rows = {r.id: r for r in (await s.execute(select(ChunkRow).where(ChunkRow.id.in_(ids)))).scalars()}
    by_version = {d.version_id: d for d in (live or {}).values()}
    out: list[Candidate] = []
    for i in ids:
        r = rows.get(i)
        if r is None:
            continue
        wiki = r.corpus == "wiki"
        out.append(Candidate(chunk_id=r.id, source_type="wiki" if wiki else "repository", path=r.path, title=r.title, text=r.text, tokens=r.tokens,
                             line_start=r.line_start, line_end=r.line_end, version_id=r.wiki_version_id, via=via,  # type: ignore[arg-type]
                             wiki_slug=r.path if wiki else None, dense_rank=dense.get(i), keyword_rank=keyword.get(i),
                             techniques=["CE-04", "CE-05"]))
        if wiki and r.wiki_version_id in by_version:
            out[-1].title = f"{by_version[r.wiki_version_id].title} > {r.title}"
    return out


async def repo_for_namespace(s: AsyncSession, repository_id: str | None) -> Repository | None:
    """The repository row (for its name in headers)."""
    return await s.get(Repository, repository_id) if repository_id else None
