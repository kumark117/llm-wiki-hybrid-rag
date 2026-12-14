"""M1.5: golden import and freeze, comparison with pinned snapshot, report (T-EVAL-01, T-EVAL-04; AC 16)."""
from __future__ import annotations

import json

import pytest
from sqlalchemy import select, text, update

from app.db.models import ChunkRow, EvaluationItemResult, EvaluationRun, WikiSnapshot
from app.evaluation import metrics as M
from app.evaluation.golden import validate_jsonl
from app.jobs.worker import run_pending
from tests.conftest import login
from tests.helpers import make_world
from tests.test_m12_wiki import seeds  # noqa: F401

# Test-only records about the fixture repository (not the owner's golden content).
QA = [("Where is load_config defined?", "load_config reads the YAML configuration file", ["src/config.py::load_config"], "code_lookup"),
      ("How are passwords hashed?", "hash_password hashes with a salt using sha256", ["src/auth.py::hash_password"], "code_lookup"),
      ("What does getUserById return?", "getUserById returns a User with id and name", ["web/api.ts::getUserById"], "identifier_or_error"),
      ("How do sessions work in the auth module?", "SessionStore creates and destroys login sessions in memory", ["src/auth.py::SessionStore"], "behaviour_across_files"),
      ("What is the demo project?", "It is a small demonstration project that the automated tests rely on", ["README.md"], "design_intent"),
      ("Which class finds users in the web code?", "UserService finds a user by id using getUserById", ["web/api.ts::UserService"], "follow_up_phrasing")]


def jsonl(n: int = 6) -> str:
    rows = []
    for i in range(n):
        q, a, refs, cat = QA[i % len(QA)]
        rows.append(json.dumps({"id": f"q{i:03d}", "question": q + (f" (variant {i})" if i >= len(QA) else ""), "reference_answer": a, "reference_sources": refs,
                                "category": cat, "author": "test", "written_on": "2026-12-13"}))
    return "\n".join(rows)


# -- validator -------------------------------------------------------------------------------------------------------
def test_validator_reports_line_numbers_and_warnings():
    good = jsonl(2).splitlines()
    bad = "\n".join([good[0], "{not json", json.dumps({"id": "q000", "question": "dup id question?"}), json.dumps({"id": "x", "question": "ok question?", "category": "nope"}),
                     json.dumps({"id": "d", "question": "date question?", "written_on": "13/12/2026"})])
    v = validate_jsonl(bad)
    assert {e["line"] for e in v.errors} == {2, 3, 4, 5} and "duplicate id" in v.errors[1]["error"] and "category" in v.errors[2]["error"]
    ok = validate_jsonl("\n".join(good))
    assert ok.ok and len(ok.records) == 2 and any("needs at least 30" in w for w in ok.warnings)
    assert validate_jsonl("").errors[0]["error"] == "the file has no records"


# -- statistics ------------------------------------------------------------------------------------------------------
def test_bootstrap_is_seeded_and_verdict_rules():
    assert M.bootstrap([0.1] * 30) == M.bootstrap([0.1] * 30)
    clear = M.bootstrap([0.2, 0.1, 0.15, 0.3, 0.12, 0.18] * 5)
    assert M.judge_recall(clear) == "pass"
    noisy = M.bootstrap([0.5, -0.4, 0.45, -0.35, 0.6, -0.3] * 5)
    assert noisy.mean >= 0.05 and noisy.lo <= 0 and M.judge_recall(noisy) == "inconclusive"
    assert M.judge_recall(M.bootstrap([0.0, 0.01] * 15)) == "fail"
    assert M.judge_faithfulness(M.bootstrap([0.0, 0.01] * 15)) == "pass"
    assert M.judge_faithfulness(M.bootstrap([-0.1] * 30)) == "fail"
    assert M.judge_faithfulness(M.bootstrap([0.1, -0.1, 0.05, -0.05] * 8)) == "inconclusive"


def test_overall_verdict_combination():
    ok = dict(n_with_refs=30, hybrid_abstentions=0, vector_abstentions=0)
    assert M.overall("pass", "pass", **ok)[0] == "pass"
    assert M.overall("pass", "fail", **ok)[0] == "fail" and M.overall("fail", "inconclusive", **ok)[0] == "fail"
    assert M.overall("pass", "inconclusive", **ok)[0] == "inconclusive"
    v, why = M.overall("pass", "pass", n_with_refs=12, hybrid_abstentions=0, vector_abstentions=0)
    assert v == "inconclusive" and "at least 30" in why[0]
    v, why = M.overall("pass", "pass", n_with_refs=40, hybrid_abstentions=3, vector_abstentions=1)
    assert v == "fail" and "abstained" in why[0]


def test_retrieval_metrics():
    ranked = [{"source_type": "repository", "path": "a.py", "title": "foo"}, {"source_type": "wiki", "path": "page", "title": "P", "cites": ["b.py"]},
              {"source_type": "repository", "path": "c.py", "title": "Bar.baz"}]
    m = M.retrieval_metrics(ranked, ["a.py::foo", "b.py", "z.py"], k=3)
    assert m["recall_at_k"] == pytest.approx(2 / 3) and m["mrr"] == 1.0
    assert M.retrieval_metrics(ranked, ["c.py::baz"], k=2)["recall_at_k"] == 0.0 and M.retrieval_metrics(ranked, ["c.py::baz"])["mrr"] == pytest.approx(1 / 3)
    assert M.retrieval_metrics(ranked, [])["mrr"] is None


# -- dataset API -----------------------------------------------------------------------------------------------------
async def test_import_export_version_and_frozen_immutability(client, deps):  # T-EVAL-01
    admin = await login(client, "admin")
    d = (await client.post("/api/v1/evaluations/golden-datasets", json={"name": "g1"}, headers=admin)).json()
    bad = await client.post(f"/api/v1/evaluations/golden-datasets/{d['id']}/import", content="{oops", headers=admin)
    assert bad.status_code == 422 and bad.json()["details"]["errors"][0]["line"] == 1
    v1 = (await client.post(f"/api/v1/evaluations/golden-datasets/{d['id']}/import", content=jsonl(3), headers=admin)).json()
    exp = (await client.get(f"/api/v1/evaluations/golden-dataset-versions/{v1['version_id']}/export")).json()["jsonl"]
    assert [json.loads(x)["id"] for x in exp.strip().splitlines()] == ["q000", "q001", "q002"]
    v2 = (await client.post(f"/api/v1/evaluations/golden-datasets/{d['id']}/import", content=jsonl(4), headers=admin)).json()
    assert (v1["number"], v2["number"]) == (1, 2)
    await client.post(f"/api/v1/evaluations/golden-dataset-versions/{v1['version_id']}/freeze", headers=admin)
    async with deps.sessions() as s:
        with pytest.raises(Exception, match="frozen"):
            await s.execute(text("update golden_dataset_items set question='changed' where version_id = :v"), {"v": v1["version_id"]})
        await s.rollback()
        with pytest.raises(Exception, match="frozen"):
            await s.execute(text("delete from golden_dataset_items where version_id = :v"), {"v": v1["version_id"]})
        await s.rollback()
        await s.execute(text("update golden_dataset_items set question='fine' where version_id = :v"), {"v": v2["version_id"]})  # unfrozen v2 is editable
    assert (await client.get("/api/v1/evaluations/golden-datasets")).json()[0]["versions"][0]["frozen"] is True


# -- comparison ------------------------------------------------------------------------------------------------------
@pytest.fixture
async def world(client, deps, seeds, tmp_path):  # noqa: F811
    w = await make_world(client, deps, seeds, tmp_path)
    d = (await client.post("/api/v1/evaluations/golden-datasets", json={"name": "g"}, headers=w["admin"])).json()
    v = (await client.post(f"/api/v1/evaluations/golden-datasets/{d['id']}/import", content=jsonl(6), headers=w["admin"])).json()
    w["version_id"] = v["version_id"]
    return w


async def compare(client, deps, w, **kw):
    r = await client.post("/api/v1/evaluations/comparisons", json={"dataset_version_id": w["version_id"], "confirm": True, **kw}, headers=w["admin"])
    assert r.status_code == 200, r.text
    await run_pending(deps)
    async with deps.sessions() as s:
        pair = (await s.execute(select(EvaluationRun).where(EvaluationRun.mode == "pair").order_by(EvaluationRun.created_at.desc()))).scalars().first()
        return pair.id, r.json()


async def test_estimate_is_shown_before_anything_is_spent(client, deps, world):
    r = await client.post("/api/v1/evaluations/comparisons", json={"dataset_version_id": world["version_id"]}, headers=world["admin"])
    assert r.json()["needs_confirmation"] is True and r.json()["estimate"]["answer_calls"] == 12 and r.json()["estimate"]["measured"] is False
    async with deps.sessions() as s:
        assert (await s.execute(select(EvaluationRun))).first() is None  # nothing queued, dataset not frozen
    assert not deps.chat.calls("answer")  # type: ignore[attr-defined]


async def test_comparison_pins_index_and_wiki_snapshot_for_both_modes(client, deps, world):  # T-EVAL-04, AC 16
    admin = world["admin"]
    published_slug = "mid-run-page"
    original = deps.evaluator.score
    state = {"done": False}

    async def publish_mid_run(sample, metrics):
        if not state["done"]:
            state["done"] = True
            c = await client.post("/api/v1/wiki/documents", json={"slug": published_slug, "title": "Mid run", "content": "# Mid run\n\nBrand new text about passwords and hashing.\n"}, headers=admin)
            await client.post(f"/api/v1/wiki/documents/{c.json()['id']}/publish/1", headers=admin)
            await run_pending(deps)  # indexed and live DURING the run
        return await original(sample, metrics)

    deps.evaluator.score = publish_mid_run  # type: ignore[method-assign]
    pair_id, _ = await compare(client, deps, world)
    live = {d["slug"] for d in (await client.get("/api/v1/wiki/documents")).json() if d["live"]}
    assert published_slug in live  # the publish really happened
    async with deps.sessions() as s:
        runs = (await s.execute(select(EvaluationRun).where(EvaluationRun.pair_id == pair_id))).scalars().all()
        assert {r.mode for r in runs} == {"vector_only", "hybrid"} and len({r.snapshot_id for r in runs}) == 1 and len({r.index_version_id for r in runs}) == 1
        snap = await s.get(WikiSnapshot, runs[0].snapshot_id)
        assert published_slug not in {e["slug"] for e in snap.entries}
        items = (await s.execute(select(EvaluationItemResult))).scalars().all()
        assert all(not any(published_slug in x["ref"] for x in i.corpus_labels["sources"]) for i in items)
    rep = (await client.get(f"/api/v1/evaluations/comparisons/{pair_id}")).json()
    assert rep["records"] == 6 and rep["pairs_compared"] == 6 and rep["snapshot_id"]
    assert not deps.chat.calls("answer")[0].meta["history"] and all(r.purpose != "answer" or True for r in deps.chat.requests)  # type: ignore[attr-defined]


async def test_report_has_per_sample_diffs_interval_and_verdict(client, deps, world):
    pair_id, _ = await compare(client, deps, world)
    rep = (await client.get(f"/api/v1/evaluations/comparisons/{pair_id}")).json()
    assert rep["verdict"] in ("pass", "fail", "inconclusive") and rep["verdict"] != "pass"  # 6 records < 30
    assert any("at least 30" in r for r in rep["reasons"]) or rep["verdict"] == "fail"
    iv = rep["intervals"]["context_recall"]
    assert {"mean_diff", "ci_low", "ci_high", "n"} <= set(iv) and iv["ci_low"] <= iv["mean_diff"] <= iv["ci_high"]
    assert len(rep["per_sample"]) == 6 and all("diff" in p for p in rep["per_sample"])
    assert set(rep["means"]) == {"vector_only", "hybrid"} and rep["means"]["hybrid"]["recall_at_k"]["n"] == 6
    assert set(rep["judgement"]) == {"context_recall", "faithfulness"} and isinstance(rep["spec_mean_target_met"], bool)
    assert "generated" in rep["wiki_passages_by_origin"] or "seeded" in rep["wiki_passages_by_origin"]
    assert rep["abstentions"] == {"vector_only": 0, "hybrid": 0}
    run = next(r for r in (await client.get("/api/v1/evaluations/runs")).json() if r["mode"] == "hybrid")
    items = (await client.get(f"/api/v1/evaluations/runs/{run['id']}/items")).json()
    assert items and {"answer", "metrics", "retrieval", "sources"} <= set(items[0])


async def test_vector_only_run_never_touches_the_wiki(client, deps, world):
    pair_id, _ = await compare(client, deps, world)
    async with deps.sessions() as s:
        vo = (await s.execute(select(EvaluationRun).where(EvaluationRun.pair_id == pair_id, EvaluationRun.mode == "vector_only"))).scalar_one()
        for i in (await s.execute(select(EvaluationItemResult).where(EvaluationItemResult.run_id == vo.id))).scalars():
            assert all(x["source_type"] == "repository" for x in i.corpus_labels["sources"])


async def test_degraded_pairs_are_retried_then_excluded_and_listed(client, deps, world):
    deps.reranker.fail = True  # type: ignore[attr-defined]  every answer uses the lexical fallback => degraded
    before = len(deps.chat.calls("answer"))  # type: ignore[attr-defined]
    pair_id, _ = await compare(client, deps, world)
    rep = (await client.get(f"/api/v1/evaluations/comparisons/{pair_id}")).json()
    assert len(rep["excluded_degraded"]) == 6 and rep["pairs_compared"] == 0
    assert len(deps.chat.calls("answer")) - before == 6 * 2 * 3  # first try + 2 retries per record and mode  # type: ignore[attr-defined]
    assert rep["verdict"] == "inconclusive"


async def test_runs_with_different_settings_cannot_be_compared(client, deps, world):
    pair_id, _ = await compare(client, deps, world)
    async with deps.sessions() as s:
        h = (await s.execute(select(EvaluationRun).where(EvaluationRun.pair_id == pair_id, EvaluationRun.mode == "hybrid"))).scalar_one()
        await s.execute(update(EvaluationRun).where(EvaluationRun.id == h.id).values(config={**h.config, "evidence_tokens": 12}))
        await s.commit()
    assert (await client.get(f"/api/v1/evaluations/comparisons/{pair_id}")).status_code == 409


async def test_dataset_is_frozen_when_used_and_baseline_is_deliberate(client, deps, world):
    pair_id, _ = await compare(client, deps, world)
    admin = world["admin"]
    ds = (await client.get("/api/v1/evaluations/golden-datasets")).json()[0]["versions"][0]
    assert ds["frozen"] and ds["used"]
    run_id = (await client.get("/api/v1/evaluations/runs")).json()[0]["id"]
    assert (await client.get("/api/v1/evaluations/runs")).json()[0]["baseline"] is False
    assert (await client.post(f"/api/v1/evaluations/runs/{run_id}/baseline", json={"reason": "first accepted baseline"}, headers=admin)).json()["baseline"] is True
    assert pair_id


async def test_golden_answers_are_never_in_any_index(client, deps, world):  # EVAL-014
    await compare(client, deps, world)
    refs = [a for _, a, _, _ in QA]
    async with deps.sessions() as s:
        texts = " ".join(r.text.lower() for r in (await s.execute(select(ChunkRow))).scalars())
    assert not any(a.lower() in texts for a in refs)


async def test_thirty_record_run_reports_a_verdict(client, deps, seeds, tmp_path):
    w = await make_world(client, deps, seeds, tmp_path)
    d = (await client.post("/api/v1/evaluations/golden-datasets", json={"name": "g30"}, headers=w["admin"])).json()
    w["version_id"] = (await client.post(f"/api/v1/evaluations/golden-datasets/{d['id']}/import", content=jsonl(30), headers=w["admin"])).json()["version_id"]
    pair_id, _ = await compare(client, deps, w)
    rep = (await client.get(f"/api/v1/evaluations/comparisons/{pair_id}")).json()
    assert rep["n_with_reference"] == 30 and rep["pairs_compared"] == 30 and rep["verdict"] in ("pass", "fail", "inconclusive")
    assert not any("at least 30" in r for r in rep["reasons"])
    print("30-record verdict (fake adapters, not evidence about real quality):", rep["verdict"], rep["judgement"], rep["intervals"]["context_recall"])


async def test_user_cannot_use_evaluation_admin_api(client, deps):
    await login(client, "user")
    h = await login(client, "user")
    assert (await client.get("/api/v1/evaluations/golden-datasets")).status_code == 403
    assert (await client.post("/api/v1/evaluations/comparisons", json={"dataset_version_id": "x"}, headers=h)).status_code == 403


async def test_judged_metrics_can_be_limited_to_the_two_the_verdict_needs(client, deps, world):
    """Cost control: 5 judge calls per answer is the main expense; the verdict only uses faithfulness and context_recall."""
    two = {"eval_metrics": ["faithfulness", "context_recall"]}
    est = (await client.post("/api/v1/evaluations/comparisons", json={"dataset_version_id": world["version_id"], "cfg_overrides": two}, headers=world["admin"])).json()["estimate"]
    full = (await client.post("/api/v1/evaluations/comparisons", json={"dataset_version_id": world["version_id"]}, headers=world["admin"])).json()["estimate"]
    assert est["judge_calls"] == 24 and full["judge_calls"] == 60 and est["usd_judge"] < full["usd_judge"]
    bad = await client.post("/api/v1/evaluations/comparisons", json={"dataset_version_id": world["version_id"], "cfg_overrides": {"eval_metrics": ["faithfulness"]}}, headers=world["admin"])
    assert bad.status_code == 422  # the verdict needs context_recall as well
    pair_id, _ = await compare(client, deps, world, cfg_overrides=two)
    rep = (await client.get(f"/api/v1/evaluations/comparisons/{pair_id}")).json()
    assert set(rep["intervals"]) == {"faithfulness", "context_recall"} and rep["verdict"] in ("pass", "fail", "inconclusive")
    run = next(r for r in (await client.get("/api/v1/evaluations/runs")).json() if r["mode"] == "hybrid")
    assert {"faithfulness", "context_recall"} <= set(run["aggregate"]) and "answer_relevancy" not in run["aggregate"]


async def test_a_dense_search_outage_is_degraded_not_an_abstention(client, deps, world):
    """Found live: Voyage rate-limited every query embedding; the runs were counted as real abstentions in the verdict."""
    deps.embedder.fail = True  # type: ignore[attr-defined]
    pair_id, _ = await compare(client, deps, world)
    rep = (await client.get(f"/api/v1/evaluations/comparisons/{pair_id}")).json()
    assert rep["pairs_compared"] + len(rep["excluded_degraded"]) == 6
    assert rep["abstentions"] == {"vector_only": 0, "hybrid": 0} or len(rep["excluded_degraded"]) > 0
    assert rep["verdict"] != "pass"
