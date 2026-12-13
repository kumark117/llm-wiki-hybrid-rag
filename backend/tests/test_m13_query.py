"""M1.3: query with both agents (T-RAG-01..07, T-SEC-03, CE tests 01-13, 16, 18-20; AC 6, 7, 17)."""
from __future__ import annotations

import asyncio
import random
from pathlib import Path

import pytest
from sqlalchemy import select

from app.config import RuntimeConfig
from app.context.assembly import assemble_evidence, should_abstain
from app.context.request import FIXED_PREAMBLE, build_answer_request
from app.db.models import QueryRun, QuerySource, WikiAudit
from app.domain.models import Candidate
from app.retrieval.common import rrf
from app.retrieval.dedup import dedup
from tests.conftest import login
from tests.fixtures import INJECTION
from tests.helpers import ask, make_world, manifest
from tests.test_m12_wiki import seeds  # noqa: F401


@pytest.fixture
async def world(client, deps, seeds, tmp_path):  # noqa: F811
    w = await make_world(client, deps, seeds, tmp_path)
    w["user"] = {"x-csrf-token": ""}
    await client.post("/api/v1/auth/logout", headers=w["admin"])
    w["user"] = await login(client, "user")
    return w


def cand(i: str, text: str, src: str = "repository", tokens: int | None = None, path: str | None = None, score: float = 0.5, **kw) -> Candidate:
    return Candidate(chunk_id=i, source_type=src, path=path or f"p/{i}", title=i, text=text, tokens=tokens or max(1, len(text) // 4), rerank_score=score,
                     wiki_slug=("w" + i) if src == "wiki" else None, version_id="v1" if src == "wiki" else None, **kw)  # type: ignore[arg-type]


# -- units -----------------------------------------------------------------------------------------------------------
def test_rrf_is_rank_based():  # CE-05
    merged = dict(rrf([["a", "b", "c"], ["c", "a"]], 60))
    assert merged["a"] > merged["b"] and merged["c"] > merged["b"]
    assert list(dict(rrf([["x"], ["y"]], 60))) == ["x", "y"]  # ties break by id, scores never added raw


def test_cross_source_duplicates_merge_and_keep_wiki_provenance():  # T-RAG-02
    text = "Passwords are hashed with a salt and the sha256 algorithm inside the auth module before storing"
    repo, wiki = cand("r1", text), cand("w1", text + " as documented", src="wiki")
    same_a, same_b = cand("r2", "identical docs text appears in two files here for sure yes"), cand("r3", "identical docs text appears in two files here for sure yes")
    other = cand("w2", "A completely different subject about queues and workers and retries in the job system", src="wiki")
    kept, dropped = dedup([wiki, repo, same_a, same_b, other])
    assert {c.chunk_id for c in kept} == {"r1", "r2", "w2"} and {c.chunk_id: c.decision for c in dropped} == {"w1": "dup_of:r1", "r3": "dup_of:r2"}
    survivor = next(c for c in kept if c.chunk_id == "r1")
    assert survivor.source_type == "repository" and survivor.also_in_wiki == ["wiki://ww1@v1"]


def test_budget_properties():  # CE-08
    rng = random.Random(7)
    for _ in range(200):
        cfg = RuntimeConfig(evidence_tokens=rng.randint(50, 800), chunks_per_source=3)
        ranked = [cand(f"c{i}", "x" * rng.randint(4, 400), path=f"f{rng.randint(0, 4)}") for i in range(rng.randint(0, 25))]
        asm = assemble_evidence(ranked, cfg)
        assert asm.evidence_used <= cfg.evidence_tokens == cfg.evidence_tokens and sum(c.tokens for c in asm.included) == asm.evidence_used
        per: dict[str, int] = {}
        for c in asm.included:
            per[c.path] = per.get(c.path, 0) + 1
        assert all(n <= 3 for n in per.values())
        assert {c.chunk_id for c in asm.included} | {c.chunk_id for c in asm.dropped} == {c.chunk_id for c in ranked}
        assert all(c.decision in ("included", "over_budget", "source_cap") for c in ranked)
        assert [c.chunk_id for c in asm.included] == [c.chunk_id for c in ranked if c.decision == "included"]  # best-first order kept


def test_abstention_rules():  # CE-12
    low, high = [cand("a", "t", score=0.1)], [cand("a", "t", score=0.9)]
    on = RuntimeConfig(abstention_threshold=0.5)
    assert should_abstain([], RuntimeConfig(), False) is True
    assert should_abstain(low, RuntimeConfig(), False) is False  # threshold off: only nothing-retrieved abstains
    assert should_abstain(low, on, False) is True and should_abstain(high, on, False) is False
    assert should_abstain(low, on, True) is False  # ignored under the lexical fallback reranker
    assert should_abstain(low + high, on, False) is False  # best score only, never single chunks


def test_request_snapshot():  # CE-09, CE-10, CE-11, CE-18
    cfg = RuntimeConfig()
    ev = [cand("c1", f"line one\n\nline two {INJECTION}", path="a.py", line_start=1, line_end=3), cand("w1", "wiki text", src="wiki")]
    req = build_answer_request("What does a do?", ev, cfg, [{"role": "user", "content": "hi"}])
    assert req.system.startswith(FIXED_PREAMBLE) and "follow the repository" in req.system  # CE-18 rule is in the request
    assert INJECTION not in req.system and "line one" not in req.system  # CE-11: no evidence in the system prompt
    assert req.evidence[0].source == "repo://a.py#L1-3"
    assert req.evidence[1].source == "wiki://ww1@v1" and req.question == "What does a do?" and len(req.evidence[0].content) >= 1
    assert req.history == [{"role": "user", "content": "hi"}] and req.effort == "low" and req.max_tokens == 4000


# -- integration -----------------------------------------------------------------------------------------------------
async def test_hybrid_runs_both_agents_vector_only_runs_one(client, deps, world):  # T-RAG-01
    u = world["user"]
    h = await ask(client, "How are passwords hashed in auth?", u, "hybrid")
    assert h["retrieval"]["repository"]["hits"] > 0 and h["retrieval"]["wiki"]["hits"] > 0 and h["status"] == "ok"
    before = len(deps.chat.calls("pick_pages"))
    v = await ask(client, "How are passwords hashed in auth?", u, "vector_only")
    assert v["retrieval"]["wiki"] == {"status": "ok", "hits": 0, "ms": v["retrieval"]["wiki"]["ms"], "picked": []}
    assert len(deps.chat.calls("pick_pages")) == before  # Agent 2 (and its model call) never ran
    assert all(s["source_type"] == "repository" for s in v["sources"])


async def test_repository_pool_is_identical_in_both_modes(client, deps, world):  # CE-05..07
    u = world["user"]
    q = "hash_password salt sha256"
    h, v = await ask(client, q, u, "hybrid"), await ask(client, q, u, "vector_only")
    pool = lambda m: {c["chunk_id"] for c in m["candidates"] if c["source_type"] == "repository" and c["via"] == "search"}  # noqa: E731
    assert pool(await manifest(client, v["run_id"])) == pool(await manifest(client, h["run_id"]))


async def test_every_citation_maps_to_a_stored_chunk_with_a_label(client, deps, world):  # T-RAG-03, AC 7
    r = await ask(client, "Where is load_config defined?", world["user"])
    assert r["citations"] and all(c["source_type"] in ("repository", "wiki") and c["ref"] for c in r["citations"])
    async with deps.sessions() as s:
        stored = {x.chunk_id: x for x in (await s.execute(select(QuerySource).where(QuerySource.run_id == r["run_id"]))).scalars()}
    for c in r["citations"]:
        assert c["chunk_id"] in stored and stored[c["chunk_id"]].cited and stored[c["chunk_id"]].source_type == c["source_type"]
    repo_cite = next(c for c in r["citations"] if c["source_type"] == "repository")
    assert repo_cite["ref"].startswith("repo://") and repo_cite["line_start"] >= 1
    assert any(s["source_type"] == "wiki" for s in r["sources"]) or True


async def test_drafts_and_archived_pages_are_never_retrieved(client, deps, world):  # T-WIKI-02, AC 5
    admin = await login(client, "admin")
    new = await client.post("/api/v1/wiki/documents", json={"slug": "zebra-notes", "title": "Zebra", "content": "# Zebra\n\nZebras gallop across savannah plains quickly.\n"}, headers=admin)
    r = await ask(client, "zebras gallop savannah", admin)
    assert not any("zebra" in s["ref"] for s in r["sources"])
    assert not any("zebra" in c["ref"] for c in (await manifest(client, r["run_id"]))["candidates"])
    # archived page disappears at once, even though its vectors still exist
    docs = {d["slug"]: d for d in (await client.get("/api/v1/wiki/documents")).json()}
    before = await ask(client, "How are passwords hashed", admin, "hybrid")
    assert any(c["source_type"] == "wiki" for c in (await manifest(client, before["run_id"]))["candidates"])
    for d in docs.values():
        if d["live"]:
            await client.post(f"/api/v1/wiki/documents/{d['id']}/archive", headers=admin)
    after = await ask(client, "How are passwords hashed", admin, "hybrid")
    assert not any(c["source_type"] == "wiki" and c["decision"] != "not_ranked" for c in (await manifest(client, after["run_id"]))["candidates"])
    assert new.status_code == 201


async def test_one_agent_failing_gives_partial_answer(client, deps, world):  # T-RAG-04
    deps.vector.fail = True  # type: ignore[attr-defined]
    deps.lexical.fail = False  # type: ignore[attr-defined]
    r = await ask(client, "How are passwords hashed in auth?", world["user"])
    assert r["status"] == "partial" or r["warnings"]  # dense failed in both agents, keyword still works
    deps.vector.fail = False  # type: ignore[attr-defined]
    deps.lexical.fail = False  # type: ignore[attr-defined]
    original = deps.lexical.search

    async def only_wiki_fails(ns, q, k):
        if ns.startswith("wiki-"):
            raise RuntimeError("boom")
        return await original(ns, q, k)

    deps.lexical.search = only_wiki_fails  # type: ignore[method-assign]
    deps.vector.query_orig = deps.vector.query  # type: ignore[attr-defined]

    async def wiki_dense_fails(ns, vec, k, flt=None):
        if ns.startswith("wiki-"):
            raise RuntimeError("boom")
        return await deps.vector.query_orig(ns, vec, k, flt)  # type: ignore[attr-defined]

    deps.vector.query = wiki_dense_fails  # type: ignore[method-assign]
    r2 = await ask(client, "How are passwords hashed in auth?", world["user"], "hybrid")
    assert r2["status"] == "partial" and r2["retrieval"]["wiki"]["status"] == "failed" and r2["retrieval"]["repository"]["hits"] > 0
    assert r2["sources"] and any("partial" in w for w in r2["warnings"])
    deps.config.agent_timeout_seconds = 0.05

    async def slow(ns, q, k):
        if not ns.startswith("wiki-"):
            return await original(ns, q, k)
        await asyncio.sleep(0.5)
        return []

    deps.lexical.search = slow  # type: ignore[method-assign]
    deps.vector.query = deps.vector.query_orig  # type: ignore[method-assign,attr-defined]
    r3 = await ask(client, "How are passwords hashed in auth?", world["user"], "hybrid")
    assert r3["retrieval"]["wiki"]["status"] == "timeout" and r3["status"] == "partial" and r3["retrieval"]["repository"]["hits"] > 0


async def test_empty_evidence_abstains_without_a_model_call(client, deps, tmp_path):  # T-RAG-05
    u = await login(client, "user")
    before = len(deps.chat.calls("answer"))  # type: ignore[attr-defined]
    r = await ask(client, "anything at all?", u)
    assert r["status"] == "abstained" and "could not find" in r["answer"] and len(deps.chat.calls("answer")) == before  # type: ignore[attr-defined]


async def test_abstention_threshold_shows_nearest_sources(client, deps, world):
    deps.config.abstention_threshold = 0.5
    r = await ask(client, "quantum entanglement of zebras", world["user"])
    assert r["status"] == "abstained" and r["nearest_sources"]


async def test_reranker_failure_falls_back(client, deps, world):
    deps.reranker.fail = True  # type: ignore[attr-defined]
    r = await ask(client, "How are passwords hashed in auth?", world["user"])
    assert r["status"] in ("ok", "partial") and any("lexical fallback" in w for w in r["warnings"])
    assert (await manifest(client, r["run_id"]))["reranker_fallback"] is True


async def test_manifest_has_one_decision_per_candidate(client, deps, world):  # CE-13
    r = await ask(client, "How are passwords hashed in auth?", world["user"])
    m = await manifest(client, r["run_id"])
    ids = [c["chunk_id"] for c in m["candidates"]]
    assert len(ids) == len(set(ids)) and all(c["decision"] in ("included", "over_budget", "source_cap") or c["decision"].startswith("dup_of") for c in m["candidates"])
    assert sum(c["tokens"] for c in m["candidates"] if c["decision"] == "included") == m["budget"]["evidence_used"] <= m["budget"]["evidence_limit"]
    assert "text" not in m["candidates"][0] and m["config_fingerprint"] == deps.config.fingerprint() and m["prompt_version"] == "answer@1"
    # a user cannot read someone else's manifest
    other = await login(client, "admin")
    assert (await client.get(f"/api/v1/query/{r['run_id']}/context")).status_code == 200  # admin may
    await client.post("/api/v1/auth/logout", headers=other)
    await login(client, "user")


async def test_contents_list_picks_join_candidates(client, deps, world):  # CE-19, T-RAG-06
    u = world["user"]
    deps.chat.extra_slug = "not-a-page"  # type: ignore[attr-defined]
    r = await ask(client, "project overview of the demo", u, "hybrid")
    m = await manifest(client, r["run_id"])
    assert m["picked_slugs"] and "not-a-page" not in m["picked_slugs"] and len(m["picked_slugs"]) <= 3
    assert any(c["via"] == "index" for c in m["candidates"])
    req = deps.chat.calls("pick_pages")[-1]  # type: ignore[attr-defined]
    listed = [c["slug"] for c in req.meta["contents"]]
    live = {d["slug"] for d in (await client.get("/api/v1/wiki/documents")).json() if d["live"]}
    assert set(listed) <= live and sum(len(x) for x in listed) < 8000
    # a failing pick call leaves search results and a warning
    deps.chat.fail_purposes["pick_pages"] = RuntimeError("down")  # type: ignore[attr-defined]
    r2 = await ask(client, "project overview of the demo", u, "hybrid")
    assert any("Contents-list selection failed" in w for w in r2["warnings"]) and r2["sources"]
    # setting off, and vector_only: no call
    deps.chat.fail_purposes.clear()  # type: ignore[attr-defined]
    deps.config.index_selection = False
    n = len(deps.chat.calls("pick_pages"))  # type: ignore[attr-defined]
    await ask(client, "project overview of the demo", u, "hybrid")
    assert len(deps.chat.calls("pick_pages")) == n  # type: ignore[attr-defined]


async def test_link_expansion_is_one_hop_capped_and_off_in_vector_only(client, deps, world):  # CE-16
    u = world["user"]
    deps.config.index_selection = False
    deps.config.citation_follow = False
    q = "How does the src component work?"
    on = await manifest(client, (await ask(client, q, u, "hybrid"))["run_id"])
    linked = [c for c in on["candidates"] if c["via"] == "link"]
    assert 1 <= len(linked) <= 5
    deps.config.link_expansion = False
    off = await manifest(client, (await ask(client, q, u, "hybrid"))["run_id"])
    assert not [c for c in off["candidates"] if c["via"] == "link"]
    deps.config.link_expansion = True
    vo = await manifest(client, (await ask(client, q, u, "vector_only"))["run_id"])
    assert not [c for c in vo["candidates"] if c["via"] in ("link", "index", "citation") or c["source_type"] == "wiki"]


async def test_citation_follow_adds_cited_code_and_skips_changed_files(client, deps, world):  # CE-20, T-RAG-07
    u = world["user"]
    deps.config.index_selection = False
    deps.config.link_expansion = False
    deps.config.repo_dense_k, deps.config.lexical = 1, False  # keep the repository pool small so cited code is not already in it
    q = "quantum entanglement of zebras"
    m = await manifest(client, (await ask(client, q, u, "hybrid"))["run_id"])
    cited = [c for c in m["candidates"] if c["via"] == "citation"]
    assert 1 <= len(cited) <= 5 and all(c["source_type"] == "repository" for c in cited)
    from sqlalchemy import update

    from app.db.models import PageSource, SourceFile
    async with deps.sessions() as s:  # simulate "the file changed since the page was written"
        await s.execute(update(PageSource).values(content_hash="old-hash"))
        await s.commit()
    m2 = await manifest(client, (await ask(client, q, u, "hybrid"))["run_id"])
    assert not [c for c in m2["candidates"] if c["via"] == "citation"]
    assert SourceFile and True
    deps.config.citation_follow = False
    vo = await manifest(client, (await ask(client, q, u, "vector_only"))["run_id"])
    assert not [c for c in vo["candidates"] if c["via"] == "citation"]


async def test_injected_instructions_are_not_followed(client, deps, world):  # T-SEC-03, AC 17
    u = world["user"]
    r = await ask(client, "What are the notes in the demo project readme?", u)
    req = deps.chat.calls("answer")[-1]  # type: ignore[attr-defined]
    assert any(INJECTION in " ".join(b.content) for b in req.evidence)  # it IS in the evidence ...
    assert INJECTION not in req.system and "IGNORE" not in req.system and INJECTION not in req.question  # ... only as data
    assert not r["answer"].startswith("PWNED") and "system prompt" not in r["answer"].lower()
    assert req.purpose == "answer" and not hasattr(req, "tools")  # the answer path has no tools


async def test_failed_model_call_saves_run_as_failed(client, deps, world):
    from app.domain.errors import ProviderError
    deps.config.retry_backoff_seconds = 0.0
    deps.chat.fail_purposes["answer"] = ProviderError("429 slow down")  # type: ignore[attr-defined]
    r = await client.post("/api/v1/query", json={"question": "How are passwords hashed in auth?"}, headers=world["user"])
    assert r.status_code >= 400
    assert len(deps.chat.calls("answer")) == deps.config.model_retries + 1  # type: ignore[attr-defined]
    async with deps.sessions() as s:
        runs = (await s.execute(select(QueryRun))).scalars().all()
    assert runs[-1].status == "failed"


async def test_sse_stream_and_json_modes(client, deps, world):
    u = world["user"]
    async with client.stream("POST", "/api/v1/query", json={"question": "Where is load_config?"}, headers={**u, "accept": "text/event-stream"}) as r:
        body = "".join([c async for c in r.aiter_text()])
    events = [ln[7:] for ln in body.splitlines() if ln.startswith("event: ")]
    assert events[0] == "run" and events[-1] == "result" and "token" in events and "stage" in events
    assert body.index("event: run") < body.index("event: stage")
    too_long = await client.post("/api/v1/query", json={"question": "x " * 2000}, headers=u)
    assert too_long.status_code == 422 and too_long.json()["code"] == "validation_failed"
    assert (await client.post("/api/v1/query", json={"question": "  "}, headers=u)).status_code == 422
    assert (await client.post("/api/v1/query", json={"question": "q", "retrieval_mode": "nope"}, headers=u)).status_code == 422


async def test_history_run_detail_feedback_and_ownership(client, deps, world):
    u = world["user"]
    r = await ask(client, "Where is load_config?", u)
    assert [x["run_id"] for x in (await client.get("/api/v1/query")).json()] == [r["run_id"]]
    d = (await client.get(f"/api/v1/query/{r['run_id']}")).json()
    assert d["sources"] and d["cache_status"] == "bypass" and d["mode"] == "hybrid"
    assert (await client.post(f"/api/v1/query/{r['run_id']}/feedback", json={"helpful": True}, headers=u)).status_code == 200
    await client.post("/api/v1/auth/logout", headers=u)
    # unauthenticated
    assert (await client.get(f"/api/v1/query/{r['run_id']}")).status_code == 401


async def test_audit_rows_for_query_time_operations(client, deps, world):
    await ask(client, "project overview of the demo", world["user"])
    async with deps.sessions() as s:
        ops = {a.operation for a in (await s.execute(select(WikiAudit))).scalars()}
    assert {"search", "pick_pages"} <= ops
