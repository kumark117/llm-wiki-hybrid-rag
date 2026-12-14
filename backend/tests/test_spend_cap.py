"""Hard spend cap: no paid call may take the running total past the cap (owner decision: US$3)."""
from __future__ import annotations

import pytest

from app.adapters.budget import BudgetedChat, BudgetedEmbedding, BudgetedJudge, BudgetedReranker, SpendGuard
from app.adapters.fakes import FakeChatModel, FakeEmbedding, FakeJudge, FakeReranker
from app.config import RuntimeConfig
from app.domain.errors import BudgetExceeded
from app.domain.models import Candidate, ChatRequest
from tests.conftest import login
from tests.fixtures import make_repo
from tests.test_m11_ingestion import ingest, register


def req(model="claude-sonnet-5-5", q="hello " * 50, max_tokens=500):
    return ChatRequest(purpose="answer", model=model, system="sys", question=q, max_tokens=max_tokens)


async def test_default_cap_is_three_dollars_and_the_ledger_accumulates(deps):
    assert RuntimeConfig().spend_cap_usd == 3.0
    guard = SpendGuard(deps.sessions, lambda: deps.config.spend_cap_usd)
    chat = BudgetedChat(FakeChatModel(), guard)
    await chat.complete(req())
    await chat.complete(req())
    s = await guard.summary()
    assert s["cap_usd"] == 3.0 and s["spent_usd"] > 0 and s["by_purpose"][0]["calls"] == 2 and s["remaining_usd"] < 3.0


async def test_a_call_that_could_pass_the_cap_is_refused_before_it_is_made(deps):
    guard = SpendGuard(deps.sessions, lambda: 0.01)
    inner = FakeChatModel()
    chat = BudgetedChat(inner, guard)
    with pytest.raises(BudgetExceeded, match="Spend cap"):
        await chat.complete(req(max_tokens=4000))  # worst case 4,000 output tokens on Sonnet = US$0.04 > US$0.01
    assert not inner.requests  # the provider was never called
    await chat.complete(req(max_tokens=100))  # a smaller worst case still fits
    assert len(inner.requests) == 1


async def test_total_across_providers_is_what_counts_and_cap_changes_apply_at_once(deps):
    cap = {"v": 3.0}
    guard = SpendGuard(deps.sessions, lambda: cap["v"])
    await guard.record("anthropic", "claude-sonnet-5-5", "answer", 2.99)
    emb = BudgetedEmbedding(FakeEmbedding(), guard)
    with pytest.raises(BudgetExceeded):
        await emb.embed(["word " * 80000])  # ~100k tokens x assumed US$0.30/M = US$0.03 > the remaining US$0.01
    cap["v"] = 4.0  # raising the cap in Settings takes effect without a restart
    out = await emb.embed(["word " * 80000])
    assert len(out) == 1 and (await guard.summary())["of_which_estimated_usd"] > 0  # Voyage prices are assumptions and flagged as such


async def test_judge_and_reranker_are_guarded_too(deps):
    guard = SpendGuard(deps.sessions, lambda: 0.0001)
    with pytest.raises(BudgetExceeded):
        await BudgetedJudge(FakeJudge(), guard, "claude-opus-5-5").judge("x" * 4000)
    with pytest.raises(BudgetExceeded):
        await BudgetedReranker(FakeReranker(), guard).rerank("q", [Candidate(chunk_id="a", source_type="repository", path="p", title="t", text="x" * 4_000_000, tokens=1_000_000)])


async def test_spend_endpoint_and_dry_run_estimate(client, deps, tmp_path):
    admin = await login(client, "admin")
    s = (await client.get("/api/v1/spend")).json()
    assert s["cap_usd"] == 3.0 and s["spent_usd"] == 0 and s["guard_active"] is False  # fakes: nothing is ever spent
    rid = await register(deps, make_repo(tmp_path / "repo"))
    _, job = await ingest(deps, rid, dry=True)
    assert job.result["embedding_tokens_estimate"] > 0 and job.result["embedding_usd_estimate"] > 0
    await ingest(deps, rid)
    _, again = await ingest(deps, rid, dry=True)
    assert again.result["embedding_tokens_estimate"] == 0  # everything is cached: a re-run would cost nothing
    assert admin


async def test_a_failed_ledger_write_is_kept_counted_and_written_later(deps):
    """A locked database must not lose a cost that was already paid (seen live with SQLite)."""
    guard = SpendGuard(deps.sessions, lambda: deps.config.spend_cap_usd)
    real_sessions, calls = guard.sessions, {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] <= 2:  # the first write attempts fail, as with "database is locked"
            raise RuntimeError("database is locked")
        return real_sessions()

    guard.sessions = flaky  # type: ignore[assignment]
    await guard.record("anthropic", "claude-sonnet-5-5", "plan", 0.5)  # must not raise
    assert guard._pending_usd() == 0.5  # counted at once, even though it is not in the database yet
    guard.sessions = real_sessions
    assert await guard.flush() == 0  # the next chance: it is written
    assert (await guard.summary())["spent_usd"] == 0.5 and guard._pending_usd() == 0.0


async def test_a_saved_cap_takes_effect_at_once_and_survives_a_restart(client, deps):
    """Found live: a cap saved in Settings did not reach the guard, and was forgotten on restart."""
    from app.bootstrap import load_saved_config  # noqa: PLC0415

    h = await login(client, "admin")
    r = await client.put("/api/v1/settings", json={"changes": {"spend_cap_usd": 7.0}, "reason": "owner decision"}, headers=h)
    assert r.status_code == 200
    assert (await client.get("/api/v1/spend")).json()["cap_usd"] == 7.0
    deps.config = RuntimeConfig()  # simulate a restart: back to the code default
    assert deps.config.spend_cap_usd == 3.0
    assert await load_saved_config(deps) is True
    assert deps.config.spend_cap_usd == 7.0
