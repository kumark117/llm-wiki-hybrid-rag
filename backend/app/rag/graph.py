"""The query graph (LangGraph): named, testable nodes over a typed state (§7.3)."""
from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Awaitable, Callable
from typing import Any

from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from sqlalchemy import update

from app.container import Deps
from app.context.assembly import Assembly, assemble_evidence, build_manifest, should_abstain
from app.context.promptstore import load_prompt
from app.context.request import build_answer_request
from app.db.models import ContextManifestRow, QueryRun, QuerySource
from app.domain.errors import ProviderError
from app.domain.models import AgentResult
from app.domain.pricing import cost_usd
from app.rag import cache as qcache
from app.rag import history as hist
from app.rag.state import QState
from app.retrieval.common import SharedQueryVector, resolve_context
from app.retrieval.dedup import dedup
from app.retrieval.repository_agent import run_repository_agent
from app.retrieval.rerank import rerank_pool
from app.retrieval.wiki_agent import run_wiki_agent

_CITE = re.compile(r"([\w./\-]+)#L\d+-L?\d+")
log = logging.getLogger("app.rag")
Node = Callable[[QState], Awaitable[dict[str, Any]]]


def build_graph(deps: Deps) -> Any:
    """Compile the graph. Nodes close over ``deps``; each has its own span, timing and stage event."""
    qvecs: dict[str, SharedQueryVector] = {}

    def node(name: str) -> Callable[[Node], Node]:
        def deco(fn: Node) -> Node:
            async def wrapped(state: QState) -> dict[str, Any]:
                t0 = time.perf_counter()
                try:
                    get_stream_writer()({"event": "stage", "data": {"stage": name, "status": "started"}})
                except Exception:  # noqa: BLE001 - outside a streaming run
                    pass
                async with deps.tracer.span(f"rag.{name}", "rag", node=name):
                    out = await fn(state)
                ms = int((time.perf_counter() - t0) * 1000)
                out["timings"] = {**out.get("timings", {}), name: ms}
                try:
                    get_stream_writer()({"event": "stage", "data": {"stage": name, "status": "done", "ms": ms}})
                except Exception:  # noqa: BLE001
                    pass
                return out

            wrapped.__name__ = name
            return wrapped

        return deco

    @node("authorize")
    async def authorize(state: QState) -> dict[str, Any]:
        """Resolve the configuration and the pinned index/Wiki view. Role checks happen in the API layer."""
        opts = state["options"]
        cfg = opts.cfg or deps.config
        mode = opts.mode or cfg.retrieval_mode
        async with deps.sessions() as s:
            qctx = await resolve_context(deps, s, index_version_id=opts.index_version_id, snapshot=opts.snapshot)
        return {"cfg": cfg, "mode": mode, "qctx": qctx, "warnings": []}

    @node("load_history")
    async def load_history(state: QState) -> dict[str, Any]:
        return await hist.load_history(deps, state)

    @node("normalize")
    async def normalize(state: QState) -> dict[str, Any]:
        return await hist.normalize_question(deps, state)

    @node("cache_lookup")
    async def cache_lookup(state: QState) -> dict[str, Any]:
        return await qcache.lookup(deps, state)

    def after_cache(state: QState) -> list[str]:
        if state.get("cached"):
            return ["respond"]
        return ["retrieve_repo", "retrieve_wiki"]

    @node("retrieve_repo")
    async def retrieve_repo(state: QState) -> dict[str, Any]:
        qv = qvecs.setdefault(state["run_id"], SharedQueryVector(deps, state["standalone"]))
        res = await run_repository_agent(deps, state["cfg"], state["standalone"], qv, state["qctx"])
        return {"repo": res, "warnings": res.warnings}

    @node("retrieve_wiki")
    async def retrieve_wiki(state: QState) -> dict[str, Any]:
        if state["mode"] != "hybrid":  # vector_only: Agent 2 is not invoked at all
            return {"wiki": AgentResult(agent="wiki"), "warnings": []}
        qv = qvecs.setdefault(state["run_id"], SharedQueryVector(deps, state["standalone"]))
        res = await run_wiki_agent(deps, state["cfg"], state["standalone"], qv, state["qctx"])
        return {"wiki": res, "warnings": res.warnings}

    @node("union_dedup")
    async def union_dedup(state: QState) -> dict[str, Any]:
        qvecs.pop(state["run_id"], None)
        repo, wiki = state["repo"], state["wiki"]
        warnings = []
        if state["mode"] == "hybrid" and wiki.status != "ok":
            warnings.append(f"Wiki agent {wiki.status}: answer is partial")
        if repo.status != "ok":
            warnings.append(f"Repository agent {repo.status}: answer is partial" if state["mode"] == "hybrid" and wiki.status == "ok" else f"Repository agent {repo.status}")
        kept, dropped = dedup([*repo.hits, *wiki.hits])
        return {"kept": kept, "dropped_dups": dropped, "warnings": warnings}

    @node("rerank")
    async def rerank(state: QState) -> dict[str, Any]:
        ranked, warns, fb = await rerank_pool(deps, state["standalone"], state["kept"])
        return {"ranked": ranked, "used_fallback": fb, "warnings": warns}

    @node("assemble_context")
    async def assemble_context(state: QState) -> dict[str, Any]:
        cfg = state["cfg"]
        abstain = should_abstain(state["ranked"], cfg, state.get("used_fallback", False))
        asm = assemble_evidence(state["ranked"], cfg) if not abstain else Assembly()
        return {"assembly": asm, "abstained": abstain}

    def after_assemble(state: QState) -> str:
        return "abstain" if state["abstained"] else "generate"

    @node("abstain")
    async def abstain(state: QState) -> dict[str, Any]:
        near = [{"ref": c.source_uri, "title": c.title, "source_type": c.source_type, "rerank_score": c.rerank_score} for c in state["ranked"][:3]]
        return {"answer": "I could not find this in the repository or the Wiki.", "citations": [], "status": "abstained", "response": None,
                "warnings": ["Abstained: not enough evidence"] if state["ranked"] else ["Abstained: nothing was retrieved"],
                "timings": {"nearest_sources": near}}

    @node("generate")
    async def generate(state: QState) -> dict[str, Any]:
        cfg = state["cfg"]
        req = build_answer_request(state["standalone"], state["assembly"].included, cfg, state.get("history") or None)
        last: Exception | None = None
        async with deps.tracer.span("model.answer", "llm", model=cfg.answer_model, effort=cfg.effort, max_tokens=cfg.answer_max_tokens) as attrs:
            for attempt in range(cfg.model_retries + 1):
                try:
                    resp = await asyncio.wait_for(deps.chat.complete(req), cfg.model_timeout_seconds)
                    break
                except (ProviderError, TimeoutError) as exc:
                    last = exc
                    attrs["retries"] = attempt + 1
                    if isinstance(exc, ProviderError) and not exc.transient:
                        raise
                    await asyncio.sleep(cfg.retry_backoff_seconds * (2 ** attempt))
            else:
                raise ProviderError("The model did not respond in time" if isinstance(last, TimeoutError) else "The model call kept failing") from last
            u = resp.usage
            attrs.update(input_tokens=u.input_tokens, output_tokens=u.output_tokens, thinking_tokens=u.thinking_tokens, cache_read_tokens=u.cache_read_tokens,
                         cache_write_tokens=u.cache_write_tokens, cost_usd=round(cost_usd(resp.model or cfg.answer_model, u), 6), retries=attrs.get("retries", 0))
        writer = get_stream_writer()
        for i in range(0, len(resp.text), 24):  # token events; citations need the full response (see docs/UNVERIFIED.md)
            writer({"event": "token", "data": {"text": resp.text[i:i + 24]}})
        return {"response": resp, "answer": resp.text}

    @node("map_citations")
    async def map_citations(state: QState) -> dict[str, Any]:
        resp, inc = state["response"], state["assembly"].included
        cites: list[dict[str, Any]] = []
        seen: set[int] = set()
        for c in (resp.citations if resp else []):
            if c.block_index in seen or not 0 <= c.block_index < len(inc):
                continue
            seen.add(c.block_index)
            ev = inc[c.block_index]
            cites.append({"n": len(cites) + 1, "chunk_id": ev.chunk_id, "source_type": ev.source_type, "ref": ev.source_uri, "title": ev.title,
                          "path": ev.path, "line_start": ev.line_start, "line_end": ev.line_end, "wiki_slug": ev.wiki_slug, "version_id": ev.version_id,
                          "via": ev.via, "cited_text": c.cited_text, "block_index": c.block_index})
        warns = [] if cites else ["The answer has no citations"]
        return {"citations": cites, "warnings": warns, "status": "ok"}

    @node("persist")
    async def persist(state: QState) -> dict[str, Any]:
        cfg, asm = state["cfg"], state["assembly"]
        wiki_stat, repo_stat = state["wiki"].status, state["repo"].status
        partial = state["mode"] == "hybrid" and (wiki_stat != "ok" or repo_stat != "ok")
        status = state["status"] if state["status"] == "abstained" else ("partial" if partial else "ok")
        manifest = build_manifest(
            run_id=state["run_id"], cfg=cfg, prompt_version=f"answer@{load_prompt('answer').version}", assembly=asm, dropped_dups=state["dropped_dups"],
            all_ranked=state["ranked"], picked_slugs=state["wiki"].picked_slugs, history=state.get("history_info", {}), abstained=state["abstained"],
            extra={"mode": state["mode"], "repository_status": repo_stat, "wiki_status": wiki_stat, "reranker_fallback": state.get("used_fallback", False),
                   "index_version_id": state["qctx"].index_version_id, "wiki_revision": state["qctx"].wiki_revision,
                   "snapshot": [{"document_id": d.document_id, "slug": d.slug, "version_id": d.version_id} for d in state["qctx"].live.values()]
                   if state["options"].snapshot is not None else None})
        usage = state["response"].usage.model_dump() if state.get("response") else {}
        warnings = list(dict.fromkeys(state.get("warnings", [])))
        cited = {c["chunk_id"] for c in state["citations"]}
        async with deps.sessions() as s:
            await s.execute(update(QueryRun).where(QueryRun.id == state["run_id"]).values(
                answer=state["answer"], status=status, standalone_question=state["standalone"], retrieval_mode=state["mode"],
                config_fingerprint=cfg.fingerprint(), index_version_id=state["qctx"].index_version_id, wiki_revision=state["qctx"].wiki_revision,
                model=cfg.answer_model, cache_status=state.get("cache_status", "bypass"), warnings=warnings, usage=usage,
                timings={k: v for k, v in state.get("timings", {}).items() if k != "nearest_sources"}))
            for i, c in enumerate(asm.included):
                s.add(QuerySource(run_id=state["run_id"], chunk_id=c.chunk_id, source_type=c.source_type, ref=c.source_uri, cited=c.chunk_id in cited,
                                  position=i, text=c.text))
            s.add(ContextManifestRow(run_id=state["run_id"], manifest=manifest))
            await s.commit()
        await qcache.store(deps, state, status, warnings, state["answer"], state["citations"])
        return {"status": status, "warnings": [], "result": {"manifest_candidates": len(manifest["candidates"])}}

    @node("respond")
    async def respond(state: QState) -> dict[str, Any]:
        if state.get("cached"):
            c = state["cached"]
            assert c is not None
            await qcache.record_hit(deps, state)
            return {"result": {**c, "run_id": state["run_id"], "cache_status": "hit"}, "answer": c["answer"], "status": c["status"]}
        warnings = list(dict.fromkeys(state.get("warnings", [])))
        asm, repo, wiki = state["assembly"], state["repo"], state["wiki"]
        result = {"run_id": state["run_id"], "answer": state["answer"], "status": state["status"], "citations": state["citations"], "warnings": warnings,
                  "mode": state["mode"], "cache_status": state.get("cache_status", "bypass"), "standalone_question": state["standalone"],
                  "retrieval": {"repository": {"status": repo.status, "hits": len(repo.hits), "ms": repo.duration_ms},
                                "wiki": {"status": wiki.status, "hits": len(wiki.hits), "ms": wiki.duration_ms, "picked": wiki.picked_slugs},
                                "included": len(asm.included), "evidence_tokens": asm.evidence_used},
                  "sources": [{"n": i, "ref": c.source_uri, "title": c.title, "source_type": c.source_type, "via": c.via, "chunk_id": c.chunk_id,
                               "wiki_slug": c.wiki_slug} for i, c in enumerate(asm.included)],
                  "ranked": [{"ref": c.source_uri, "path": c.path, "title": c.title, "source_type": c.source_type, "wiki_slug": c.wiki_slug,
                              "decision": c.decision, "cites": sorted({m.group(1) for m in _CITE.finditer(c.text)}) if c.source_type == "wiki" else []}
                             for c in state["ranked"][:40]],
                  "nearest_sources": state.get("timings", {}).get("nearest_sources", []), "timings": {k: v for k, v in state.get("timings", {}).items() if k != "nearest_sources"}}
        return {"result": result}

    g = StateGraph(QState)
    for fn in (authorize, load_history, normalize, cache_lookup, retrieve_repo, retrieve_wiki, union_dedup, rerank, assemble_context, abstain, generate,
               map_citations, persist, respond):
        g.add_node(fn.__name__, fn)
    g.add_edge(START, "authorize")
    g.add_edge("authorize", "load_history")
    g.add_edge("load_history", "normalize")
    g.add_edge("normalize", "cache_lookup")
    g.add_conditional_edges("cache_lookup", after_cache, ["retrieve_repo", "retrieve_wiki", "respond"])
    g.add_edge(["retrieve_repo", "retrieve_wiki"], "union_dedup")
    g.add_edge("union_dedup", "rerank")
    g.add_edge("rerank", "assemble_context")
    g.add_conditional_edges("assemble_context", after_assemble, ["abstain", "generate"])
    g.add_edge("generate", "map_citations")
    g.add_edge("map_citations", "persist")
    g.add_edge("abstain", "persist")
    g.add_edge("persist", "respond")
    g.add_edge("respond", END)
    return g.compile()
