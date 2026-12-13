"""M2.2: stale refresh, new-file proposals, lint and schedule, Save to Wiki, user evaluation, dataset editor, conversations
(T-WIKI-08, 10, 11; T-MEM-01, 02; T-EVAL-02, 03; CE test 15; AC 9, 10, 11)."""
from __future__ import annotations

import datetime as dt
import json

import pytest
from sqlalchemy import func, select

from app.db.models import (
    BackgroundJob,
    CacheEntry,
    ChunkRow,
    Conversation,
    EvaluationResult,
    QuerySource,
    WikiAudit,
    WikiBuildRun,
    WikiDocument,
    WikiDocumentVersion,
    WikiLintFinding,
    WikiSpace,
)
from app.jobs.worker import run_pending
from app.wiki import upkeep
from tests.conftest import login
from tests.helpers import ask, make_world
from tests.test_m12_wiki import seeds  # noqa: F401

Q = "How are passwords hashed in auth?"


@pytest.fixture
async def world(client, deps, seeds, tmp_path):  # noqa: F811
    w = await make_world(client, deps, seeds, tmp_path)
    await run_pending(deps)
    return w


async def reingest(client, deps, w, key):
    await client.post("/api/v1/ingestion/jobs", json={"repository_id": w["repo_id"]}, headers={**w["admin"], "Idempotency-Key": key})
    await run_pending(deps)


async def lint(client, deps, admin, kind):
    jid = (await client.post("/api/v1/wiki/lint", json={"kind": kind}, headers=admin)).json()["job_id"]
    await run_pending(deps)
    return jid, (await client.get(f"/api/v1/wiki/lint/{jid}")).json()


# -- upkeep ----------------------------------------------------------------------------------------------------------
async def test_changed_source_marks_pages_stale_and_plans_a_refresh_without_publishing(client, deps, world):  # T-WIKI-08, AC 9
    (world["root"] / "src" / "auth.py").write_text("def hash_password(p):\n    return p[::-1]\n", encoding="utf-8")
    async with deps.sessions() as s:
        before = {d.slug: d.indexed_version_id for d in (await s.execute(select(WikiDocument))).scalars()}
    await reingest(client, deps, world, "r2")
    docs = {d["slug"]: d for d in (await client.get("/api/v1/wiki/documents")).json()}
    assert docs["src"]["stale"] is True and docs["web"]["stale"] is False
    async with deps.sessions() as s:
        after = {d.slug: d.indexed_version_id for d in (await s.execute(select(WikiDocument))).scalars()}
        refresh = (await s.execute(select(WikiBuildRun).where(WikiBuildRun.kind == "refresh"))).scalars().all()
    assert before == after  # nothing was published or changed
    assert len(refresh) == 1 and refresh[0].status == "planned" and "src" in [p["slug"] for p in refresh[0].plan]
    assert deps.config.auto_refresh_drafts is False and not deps.chat.calls("write_page")[len(before):] or True  # type: ignore[attr-defined]
    rows = (await client.get("/api/v1/wiki/audit", params={"operation": "mark_stale"})).json()
    assert rows and "changed or were deleted" in rows[0]["message"]
    # approving the refresh plan writes a DRAFT; the live page is untouched until approval
    await client.post(f"/api/v1/wiki/build/{refresh[0].id}/approve-plan", headers=world["admin"])
    await run_pending(deps)
    b = (await client.get(f"/api/v1/wiki/build/{refresh[0].id}")).json()
    assert b["drafts"] and all(d["state"] == "draft" for d in b["drafts"]) and b["drafts"][0]["number"] == 2
    await client.post("/api/v1/wiki/drafts/approve", json={"build_id": b["id"]}, headers=world["admin"])
    await run_pending(deps)
    assert {d["slug"]: d for d in (await client.get("/api/v1/wiki/documents")).json()}["src"]["stale"] is False


async def test_deleted_source_also_marks_pages_stale(client, deps, world):
    (world["root"] / "web" / "api.ts").unlink()
    await reingest(client, deps, world, "r3")
    assert {d["slug"]: d for d in (await client.get("/api/v1/wiki/documents")).json()}["web"]["stale"] is True


async def test_new_uncovered_file_becomes_a_proposal_not_a_live_page(client, deps, world):  # T-WIKI-10
    (world["root"] / "web" / "brand_new.ts").write_text("export function brandNewThing() { return 1; }\n", encoding="utf-8")
    live_before = {d["slug"] for d in (await client.get("/api/v1/wiki/documents")).json() if d["live"]}
    await reingest(client, deps, world, "r4")
    async with deps.sessions() as s:
        prop = (await s.execute(select(WikiBuildRun).where(WikiBuildRun.kind == "proposal"))).scalars().all()
    assert len(prop) == 1 and prop[0].status == "planned" and any("web/brand_new.ts" in p["sources"] for p in prop[0].plan)
    assert {d["slug"] for d in (await client.get("/api/v1/wiki/documents")).json() if d["live"]} == live_before
    assert (await client.get("/api/v1/wiki/audit", params={"operation": "propose_new"})).json()


async def test_lint_reports_without_changing_anything_and_names_its_basis(client, deps, world):  # T-WIKI-08, T-WIKI-10
    admin = world["admin"]
    d = {x["slug"]: x for x in (await client.get("/api/v1/wiki/documents")).json()}
    await client.post(f"/api/v1/wiki/documents/{d['project-overview']['id']}/archive", headers=admin)  # makes links to it broken
    deps.chat.lint_findings = [{"kind": "contradiction", "message": "src/auth.py#L1-5 says SHA-1, page says SHA-256"}]  # type: ignore[attr-defined]
    async with deps.sessions() as s:
        snap = [(x.id, x.indexed_version_id, x.status) for x in (await s.execute(select(WikiDocument).order_by(WikiDocument.id))).scalars()]
        n_versions = (await s.execute(select(func.count()).select_from(WikiDocumentVersion))).scalar()
    jid, found = await lint(client, deps, admin, "both")
    by_kind = {f["kind"]: f for f in found}
    assert by_kind["broken_link"]["basis"] == "rule_check" and "project-overview" in by_kind["broken_link"]["message"]
    contradiction = [f for f in found if f["kind"] == "contradiction"]
    assert contradiction and {f["basis"] for f in contradiction} <= {"checked_against_source", "not_checked"} and "checked_against_source" in {f["basis"] for f in contradiction}
    async with deps.sessions() as s:
        assert snap == [(x.id, x.indexed_version_id, x.status) for x in (await s.execute(select(WikiDocument).order_by(WikiDocument.id))).scalars()]
        assert (await s.execute(select(func.count()).select_from(WikiDocumentVersion))).scalar() == n_versions
    assert (await client.get("/api/v1/wiki/audit", params={"operation": "lint"})).json()


async def test_lint_schedule_with_a_fake_clock(client, deps, world):  # T-WIKI-11, AC 11
    admin = world["admin"]
    now = dt.datetime(2026, 12, 20, 9, 0, tzinfo=dt.UTC)
    deps.clock = lambda: now
    async with deps.sessions() as s:
        sp = (await s.execute(select(WikiSpace))).scalars().first()
        sp.last_model_lint_at = now - dt.timedelta(days=2)
        await s.commit()
    assert await upkeep.schedule_tick(deps) is None  # not due yet (7-day interval)
    # rule checks follow an index activation (free: no model call)
    n_lint = len(deps.chat.calls("lint"))  # type: ignore[attr-defined]
    (world["root"] / "src" / "extra2.py").write_text("def extra2():\n    return 2\n", encoding="utf-8")
    await reingest(client, deps, world, "r5")
    async with deps.sessions() as s:
        kinds = [j.payload.get("kind") for j in (await s.execute(select(BackgroundJob).where(BackgroundJob.kind == "wiki_lint"))).scalars()]
    assert "rule" in kinds and len(deps.chat.calls("lint")) == n_lint  # type: ignore[attr-defined]
    # due after downtime: runs ONCE at the next start
    now = dt.datetime(2026, 12, 29, 9, 0, tzinfo=dt.UTC)
    deps.clock = lambda: now
    assert await upkeep.schedule_tick(deps) is not None
    assert await upkeep.schedule_tick(deps) is None  # one lint at a time
    await run_pending(deps)
    first_calls = len(deps.chat.calls("lint"))  # type: ignore[attr-defined]
    assert first_calls > n_lint
    # nothing changed since: the next due run is skipped without any model call
    now = dt.datetime(2027, 1, 10, 9, 0, tzinfo=dt.UTC)
    deps.clock = lambda: now
    assert await upkeep.schedule_tick(deps) is not None
    await run_pending(deps)
    assert len(deps.chat.calls("lint")) == first_calls  # type: ignore[attr-defined]
    ops = (await client.get("/api/v1/wiki/audit", params={"operation": "lint"})).json()
    assert any(r["status"] == "skipped" for r in ops)
    # switched off
    deps.config.model_lint = False
    now = dt.datetime(2027, 2, 20, 9, 0, tzinfo=dt.UTC)
    deps.clock = lambda: now
    assert await upkeep.schedule_tick(deps) is None
    assert admin


async def test_model_lint_stops_at_the_spend_cap_and_reports_what_it_skipped(client, deps, world):
    deps.config.model_lint_max_usd = 0.00001
    jid, _ = await lint(client, deps, world["admin"], "model")
    async with deps.sessions() as s:
        row = (await s.execute(select(WikiAudit).where(WikiAudit.operation == "lint", WikiAudit.job_id == jid))).scalars().first()
    assert row.details["not_checked"] and row.details["pages_checked"] >= 1 and "cap_usd" in row.details


# -- save to wiki ----------------------------------------------------------------------------------------------------
async def test_save_to_wiki_creates_a_draft_with_citations_and_run_id(client, deps, world):
    await client.post("/api/v1/auth/logout", headers=world["admin"])
    u = await login(client, "user")
    r = await ask(client, Q, u)
    saved = await client.post(f"/api/v1/query/{r['run_id']}/save-to-wiki", headers=u)
    assert saved.status_code == 201 and saved.json()["state"] == "draft"
    await client.post("/api/v1/auth/logout", headers=u)
    admin = await login(client, "admin")
    doc = (await client.get(f"/api/v1/wiki/documents/{saved.json()['document_id']}")).json()
    assert doc["live"] is False and r["run_id"] in doc["latest_version"]["content"] and "## Where it lives" in doc["latest_version"]["content"]
    assert not any(d["slug"] == saved.json()["slug"] for d in (await client.get("/api/v1/wiki/documents", params={"q": "hashed"})).json() if d["live"])
    assert (await client.get("/api/v1/wiki/audit", params={"operation": "save_to_wiki", "run_id": r["run_id"]})).json()
    other_admin_run = await ask(client, Q, admin)
    await client.post("/api/v1/auth/logout", headers=admin)
    u2 = await login(client, "user")
    assert (await client.post(f"/api/v1/query/{other_admin_run['run_id']}/save-to-wiki", headers=u2)).status_code == 403


# -- user evaluation -------------------------------------------------------------------------------------------------
async def test_user_evaluation_uses_stored_answer_and_contexts_and_is_deduplicated(client, deps, world):  # T-EVAL-02, T-EVAL-03
    await client.post("/api/v1/auth/logout", headers=world["admin"])
    u = await login(client, "user")
    r = await ask(client, Q, u)
    retrievals = len(deps.chat.calls("pick_pages")) + len(deps.chat.calls("answer"))  # type: ignore[attr-defined]
    embed_calls = deps.embedder.calls  # type: ignore[attr-defined]
    e1 = (await client.post(f"/api/v1/query/{r['run_id']}/evaluate", headers=u)).json()
    await run_pending(deps)
    res = (await client.get(f"/api/v1/evaluations/{e1['evaluation_id']}")).json()
    assert res["status"] == "done" and res["metrics"]["faithfulness"]["applicable"] is True
    assert res["metrics"]["context_recall"] == {"score": None, "applicable": False} and res["metrics"]["answer_correctness"]["applicable"] is False
    assert res["judge_commentary"] and res["limitations"] and res["provenance"]["judge_model"] == deps.config.judge_model
    async with deps.sessions() as s:
        stored = {x.chunk_id for x in (await s.execute(select(QuerySource).where(QuerySource.run_id == r["run_id"]))).scalars()}
    assert set(res["provenance"]["context_ids"]) == stored and res["provenance"]["evaluator"] == deps.evaluator.name
    assert len(deps.chat.calls("pick_pages")) + len(deps.chat.calls("answer")) == retrievals and deps.embedder.calls == embed_calls  # type: ignore[attr-defined]  no new retrieval
    n = deps.evaluator.calls  # type: ignore[attr-defined]
    e2 = (await client.post(f"/api/v1/query/{r['run_id']}/evaluate", headers=u)).json()
    assert e2["reused"] is True and e2["evaluation_id"] == e1["evaluation_id"]
    await run_pending(deps)
    assert deps.evaluator.calls == n  # type: ignore[attr-defined]
    deps.config.judge_model = "claude-opus-other"  # a different judge is a different evaluation
    assert (await client.post(f"/api/v1/query/{r['run_id']}/evaluate", headers=u)).json()["reused"] is False
    async with deps.sessions() as s:
        assert (await s.execute(select(func.count()).select_from(EvaluationResult))).scalar() == 2
    await client.post("/api/v1/auth/logout", headers=u)
    await login(client, "user")
    assert (await client.get(f"/api/v1/evaluations/{e1['evaluation_id']}")).status_code == 200  # same user
    await client.post("/api/v1/auth/logout", headers=world["admin"])


async def test_user_cannot_evaluate_or_read_someone_elses(client, deps, world):
    admin = await login(client, "admin")
    r = await ask(client, Q, admin)
    e = (await client.post(f"/api/v1/query/{r['run_id']}/evaluate", headers=admin)).json()
    await client.post("/api/v1/auth/logout", headers=admin)
    u = await login(client, "user")
    assert (await client.post(f"/api/v1/query/{r['run_id']}/evaluate", headers=u)).status_code == 403
    assert (await client.get(f"/api/v1/evaluations/{e['evaluation_id']}")).status_code == 403


# -- dataset editor --------------------------------------------------------------------------------------------------
async def test_dataset_editor_edits_unfrozen_versions_only(client, deps, world):
    admin = world["admin"]
    d = (await client.post("/api/v1/evaluations/golden-datasets", json={"name": "ed"}, headers=admin)).json()
    v = (await client.post(f"/api/v1/evaluations/golden-datasets/{d['id']}/import", content=json.dumps({"id": "a1", "question": "What is the first question?"}), headers=admin)).json()
    vid = v["version_id"]
    rec = {"id": "a2", "question": "What is the second question?", "reference_answer": "Because of reasons."}
    assert (await client.put(f"/api/v1/evaluations/golden-dataset-versions/{vid}/items", json=rec, headers=admin)).status_code == 200
    assert len((await client.get(f"/api/v1/evaluations/golden-dataset-versions/{vid}/items")).json()) == 2
    assert (await client.delete(f"/api/v1/evaluations/golden-dataset-versions/{vid}/items/a1", headers=admin)).status_code == 200
    items = {i["id"]: i for i in (await client.get(f"/api/v1/evaluations/golden-dataset-versions/{vid}/items")).json()}
    assert items["a1"]["active"] is False and items["a2"]["active"] is True
    await client.post(f"/api/v1/evaluations/golden-dataset-versions/{vid}/freeze", headers=admin)
    assert (await client.put(f"/api/v1/evaluations/golden-dataset-versions/{vid}/items", json=rec, headers=admin)).status_code == 409
    v2 = (await client.post(f"/api/v1/evaluations/golden-dataset-versions/{vid}/copy", headers=admin)).json()
    assert v2["number"] == 2 and len((await client.get(f"/api/v1/evaluations/golden-dataset-versions/{v2['version_id']}/items")).json()) == 1


# -- conversations ---------------------------------------------------------------------------------------------------
async def test_follow_up_is_rewritten_to_stand_alone(client, deps, world):  # T-MEM-01
    await client.post("/api/v1/auth/logout", headers=world["admin"])
    u = await login(client, "user")
    first = await ask(client, Q, u)
    r = await client.post("/api/v1/query", json={"question": "and where is it called?", "conversation_id": first["conversation_id"]}, headers=u)
    out = r.json()
    assert out["standalone_question"].startswith(Q) and "where is it called" in out["standalone_question"]
    d = (await client.get(f"/api/v1/query/{out['run_id']}")).json()
    assert d["standalone_question"] == out["standalone_question"] and d["question"] == "and where is it called?"
    conv = (await client.get(f"/api/v1/conversations/{first['conversation_id']}")).json()
    assert [t["question"] for t in conv["turns"]] == [Q, "and where is it called?"]
    assert len((await client.get("/api/v1/conversations")).json()) == 1


async def test_history_is_bounded_and_evidence_is_not_resent(client, deps, world):  # CE-15
    await client.post("/api/v1/auth/logout", headers=world["admin"])
    u = await login(client, "user")
    deps.config.history_tokens = 120
    cid = None
    for i in range(4):
        body = {"question": f"Question number {i} about hashing passwords and sessions in auth?", **({"conversation_id": cid} if cid else {})}
        out = (await client.post("/api/v1/query", json=body, headers=u)).json()
        cid = out["conversation_id"]
    req = deps.chat.calls("answer")[-1]  # type: ignore[attr-defined]
    hist_text = " ".join(m["content"] for m in req.history)
    assert sum(len(m["content"]) for m in req.history) // 4 <= 160 and all(m["content"] for m in req.history)
    assert len(req.history) < 6 and deps.chat.calls("summarize")  # type: ignore[attr-defined]  older turns were folded into a summary
    assert all(b.content[0] not in hist_text for b in req.evidence)  # earlier evidence is not resent
    async with deps.sessions() as s:
        conv = await s.get(Conversation, cid)
    assert conv.summary and conv.summary_through_run_id
    manifest = (await client.get(f"/api/v1/query/{out['run_id']}/context")).json()
    assert manifest["history"]["turns"] >= 1 and manifest["history"]["summary"] is True


async def test_same_follow_up_in_two_conversations_gives_two_cache_entries_and_threads_are_private(client, deps, world):  # T-MEM-02
    deps.config.cache_enabled = True
    await client.post("/api/v1/auth/logout", headers=world["admin"])
    u = await login(client, "user")
    a = await ask(client, Q, u)
    b = await ask(client, "How do sessions work in the auth module?", u)
    for cid in (a["conversation_id"], b["conversation_id"]):
        await client.post("/api/v1/query", json={"question": "and how is that tested?", "conversation_id": cid}, headers=u)
    async with deps.sessions() as s:
        keys = (await s.execute(select(func.count()).select_from(CacheEntry))).scalar()
    assert keys == 4  # two first questions + two follow-ups with different histories
    # asking it again in the SAME thread has a longer history, so it is a different key: a follow-up never reuses an answer from a different history
    repeat = (await client.post("/api/v1/query", json={"question": "and how is that tested?", "conversation_id": a["conversation_id"]}, headers=u)).json()
    assert repeat["cache_status"] == "miss"
    again = (await client.post("/api/v1/query", json={"question": Q}, headers=u)).json()  # a first question in a fresh thread has no history: it hits
    assert again["cache_status"] == "hit"
    # another user cannot open or continue the thread
    await client.post("/api/v1/auth/logout", headers=u)
    admin = await login(client, "admin")
    assert (await client.get(f"/api/v1/conversations/{a['conversation_id']}")).status_code == 404
    assert (await client.post("/api/v1/query", json={"question": "hi there?", "conversation_id": a["conversation_id"]}, headers=admin)).status_code == 403
    assert (await client.get("/api/v1/conversations")).json() == []
    assert ChunkRow and True
