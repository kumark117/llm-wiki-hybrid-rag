"""Agent 1: repository search (dense + keyword, fused with RRF inside the agent)."""
from __future__ import annotations

import asyncio
import time

from app.config import RuntimeConfig
from app.container import Deps
from app.domain.models import AgentResult
from app.retrieval.common import QueryContext, SharedQueryVector, hydrate, rrf


async def run_repository_agent(deps: Deps, cfg: RuntimeConfig, query: str, qvec: SharedQueryVector, qctx: QueryContext) -> AgentResult:
    """Return the repository pool. Catches its own errors and enforces its own timeout (agent error rule, §7.3).

    CONTEXT-ENG: CE-04 (parallel, separated retrieval), CE-05 (fusion inside the agent)
    Enters the window : up to ``repo_pool`` candidates (before dedup, rerank and the budget)
    Kept out          : nothing here; the pool is identical in vector_only and hybrid modes
    Why               : a pool that differs by mode would bias the Wiki comparison
    Fails how         : status failed/timeout with a warning; the other agent still answers
    Evidence          : tests/test_m13_query.py::test_repository_pool_is_identical_in_both_modes
    Settings          : repo_dense_k, repo_keyword_k, repo_pool, rrf_k, lexical, agent_timeout_seconds
    """
    t0 = time.perf_counter()
    res = AgentResult(agent="repository")
    try:
        res = await asyncio.wait_for(_search(deps, cfg, query, qvec, qctx), cfg.agent_timeout_seconds)
    except TimeoutError:
        res.status, res.warnings = "timeout", ["Repository search timed out"]
    except Exception as exc:  # noqa: BLE001 - the agent must never raise into the graph
        res.status, res.warnings = "failed", [f"Repository search failed: {type(exc).__name__}"]
    res.duration_ms = int((time.perf_counter() - t0) * 1000)
    return res


async def _search(deps: Deps, cfg: RuntimeConfig, query: str, qvec: SharedQueryVector, qctx: QueryContext) -> AgentResult:
    res = AgentResult(agent="repository")
    ns = qctx.repo_namespace
    if ns is None:
        res.warnings.append("No active repository index")
        return res
    dense: list[tuple[str, float]] = []
    keyword: list[tuple[str, float]] = []
    dense_ok = keyword_ok = True
    try:
        dense = await deps.vector.query(ns, await qvec.get(), cfg.repo_dense_k)
    except Exception:  # noqa: BLE001
        dense_ok = False
        res.warnings.append("Dense search failed; using keyword search only")
    if cfg.lexical:
        try:
            keyword = await deps.lexical.search(ns, query, cfg.repo_keyword_k)
        except Exception:  # noqa: BLE001
            keyword_ok = False
            res.warnings.append("Keyword search failed; using dense search only" if dense_ok else "Keyword search failed")
    if not dense_ok and (not keyword_ok or not cfg.lexical):
        raise RuntimeError("both searches failed")
    d_rank = {i: n for n, (i, _) in enumerate(dense, 1)}
    k_rank = {i: n for n, (i, _) in enumerate(keyword, 1)}
    fused = [i for i, _ in rrf([[i for i, _ in dense], [i for i, _ in keyword]], cfg.rrf_k)][:cfg.repo_pool]
    async with deps.sessions() as s:
        res.hits = await hydrate(s, fused, dense=d_rank, keyword=k_rank)
    return res
