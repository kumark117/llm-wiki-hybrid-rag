"""Rerank the union of both agents' pools (CE-07)."""
from __future__ import annotations

from app.container import Deps
from app.domain.models import Candidate


async def rerank_pool(deps: Deps, query: str, cands: list[Candidate]) -> tuple[list[Candidate], list[str], bool]:
    """Score every candidate with no shared cut-off; fall back to the lexical reranker if the real one fails.

    CONTEXT-ENG: CE-07 (rerank the union, no shared cut-off)
    Enters the window : nothing directly; fixes the order the budget walks
    Kept out          : nothing is dropped here
    Why               : first-stage search ranks good passages low; a separate cut per source would act as a hidden quota
    Fails how         : reranker error -> lexical fallback and a warning; scores then live on another scale (threshold ignored)
    Evidence          : tests/test_m13_query.py::test_reranker_failure_falls_back
    Settings          : reranker
    """
    if not cands:
        return [], [], False
    warnings: list[str] = []
    used_fallback = bool(getattr(deps.reranker, "is_fallback", False))
    try:
        scored = await deps.reranker.rerank(query, cands)
    except Exception:  # noqa: BLE001
        warnings.append("Reranker failed; using the lexical fallback")
        scored = await deps.fallback_reranker.rerank(query, cands)
        used_fallback = True
    out = []
    for c, sc in scored:
        c.rerank_score = float(sc)
        if "CE-07" not in c.techniques:
            c.techniques.append("CE-07")
        out.append(c)
    out.sort(key=lambda c: (-(c.rerank_score or 0.0), c.chunk_id))
    return out, warnings, used_fallback
