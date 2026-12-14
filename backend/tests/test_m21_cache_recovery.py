"""M2.1: cache (T-CACHE-01, 02), job recovery (T-JOB-01), cleanup and rollback (ING-008; AC 8, 12)."""
from __future__ import annotations

import datetime as dt

import pytest
from sqlalchemy import select, update

from app.db.models import BackgroundJob, CacheEntry, ChunkRow, IndexVersion, QueryRun
from app.jobs.reconciler import reconcile
from app.jobs.runner import run_job
from app.jobs.service import submit_job
from app.jobs.worker import run_pending
from app.rag.cache import KEY_FIELDS, cache_key
from tests.conftest import login
from tests.helpers import ask, make_world
from tests.test_m12_wiki import seeds  # noqa: F401

BASE = {"normalized_query": "q", "history_hash": "", "role_scope": "user", "retrieval_mode": "hybrid", "lexical": True, "repo_index_version": "i1",
        "wiki_revision": 5, "config_fingerprint": "f", "prompt_version": "answer@1", "generation_model": "m", "effort": "low"}
CHANGED = {"normalized_query": "q2", "history_hash": "h", "role_scope": "admin", "retrieval_mode": "vector_only", "lexical": False, "repo_index_version": "i2",
           "wiki_revision": 6, "config_fingerprint": "g", "prompt_version": "answer@2", "generation_model": "m2", "effort": "high"}


@pytest.mark.parametrize("field", KEY_FIELDS)
def test_each_key_field_changes_the_key(field):  # T-CACHE-01 (unit, one per field)
    assert cache_key({**BASE, field: CHANGED[field]})[0] != cache_key(BASE)[0]
    assert cache_key(BASE) == cache_key(dict(BASE))


@pytest.fixture
async def world(client, deps, seeds, tmp_path):  # noqa: F811
    deps.config.cache_enabled = True
    w = await make_world(client, deps, seeds, tmp_path)
    await client.post("/api/v1/auth/logout", headers=w["admin"])
    w["user"] = await login(client, "user")
    return w


Q = "How are passwords hashed in auth?"


async def test_identical_request_hits_and_skips_the_model(client, deps, world):  # AC 8
    u = world["user"]
    a = await ask(client, Q, u)
    n = len(deps.chat.calls("answer"))  # type: ignore[attr-defined]
    b = await ask(client, Q, u)
    assert a["cache_status"] == "miss" and b["cache_status"] == "hit" and b["answer"] == a["answer"] and b["run_id"] != a["run_id"]
    assert len(deps.chat.calls("answer")) == n  # type: ignore[attr-defined]
    d = (await client.get(f"/api/v1/query/{b['run_id']}")).json()  # a hit is still recorded as a run, with evidence
    assert d["cache_status"] == "hit" and d["sources"] and (await client.get(f"/api/v1/query/{b['run_id']}/context")).status_code == 200


async def test_changed_inputs_miss_instead_of_serving_stale_answers(client, deps, world):  # CACHE-004
    u, admin = world["user"], None
    await ask(client, Q, u)
    assert (await ask(client, Q, u))["cache_status"] == "hit"
    assert (await ask(client, Q, u, "vector_only"))["cache_status"] == "miss"  # mode is part of the lookup key too: a different entry, not an invalidation
    deps.config.effort = "high"
    assert (await ask(client, Q, u))["cache_status"] == "invalidated"
    deps.config.effort = "low"
    assert (await ask(client, Q, u))["cache_status"] == "hit"
    # publishing a Wiki page bumps wiki_revision => miss
    await client.post("/api/v1/auth/logout", headers=u)
    admin = await login(client, "admin")
    new = await client.post("/api/v1/wiki/documents", json={"slug": "cache-bust", "title": "Bust", "content": "# Bust\n\nSome text.\n"}, headers=admin)
    await client.post(f"/api/v1/wiki/documents/{new.json()['id']}/publish/1", headers=admin)
    await run_pending(deps)
    await client.post("/api/v1/auth/logout", headers=admin)
    u = await login(client, "user")
    assert (await ask(client, Q, u))["cache_status"] == "invalidated"
    assert (await ask(client, Q, u))["cache_status"] == "hit"
    # a new repository index version also changes the key
    admin = await login(client, "admin")
    (world["root"] / "src" / "extra.py").write_text("def extra():\n    return 1\n", encoding="utf-8")
    await client.post("/api/v1/ingestion/jobs", json={"repository_id": world["repo_id"]}, headers=admin)
    await run_pending(deps)
    await client.post("/api/v1/auth/logout", headers=admin)
    u = await login(client, "user")
    assert (await ask(client, Q, u))["cache_status"] == "invalidated"


async def test_role_scope_separates_entries(client, deps, world):
    await ask(client, Q, world["user"])
    await client.post("/api/v1/auth/logout", headers=world["user"])
    admin = await login(client, "admin")
    assert (await ask(client, Q, admin))["cache_status"] == "miss"  # same query, different role: its own entry


async def test_cache_states_miss_expired_invalidated(client, deps, world):  # T-CACHE-02
    u = world["user"]
    assert (await ask(client, "totally new question about zebras?", u))["cache_status"] == "miss"
    assert (await ask(client, Q, u))["cache_status"] == "miss"
    deps.cache.data.clear()  # type: ignore[attr-defined]  Redis lost the value but the row remains
    assert (await ask(client, Q, u))["cache_status"] == "expired"
    deps.config.model_retries = 5  # changes the configuration fingerprint only
    assert (await ask(client, Q, u))["cache_status"] == "invalidated"


async def test_degraded_answers_are_never_cached(client, deps, world):
    deps.reranker.fail = True  # type: ignore[attr-defined]
    a = await ask(client, Q, world["user"])
    assert any("fallback" in w for w in a["warnings"])
    deps.reranker.fail = False  # type: ignore[attr-defined]
    assert (await ask(client, Q, world["user"]))["cache_status"] == "miss"
    async with deps.sessions() as s:
        assert len((await s.execute(select(CacheEntry))).scalars().all()) == 1  # only the healthy answer


async def test_redis_down_bypasses_cache_with_a_warning(client, deps, world):
    deps.cache.down = True  # type: ignore[attr-defined]
    r = await ask(client, Q, world["user"])
    assert r["status"] == "ok" and r["cache_status"] == "bypass" and any("Cache unavailable" in w for w in r["warnings"])


async def test_default_is_cache_off_and_records_bypass(client, deps, seeds, tmp_path):
    deps.config.cache_enabled = False
    w = await make_world(client, deps, seeds, tmp_path)
    await client.post("/api/v1/auth/logout", headers=w["admin"])
    u = await login(client, "user")
    assert (await ask(client, Q, u))["cache_status"] == "bypass" and (await ask(client, Q, u))["cache_status"] == "bypass"


async def test_clear_cache(client, deps, world):
    await ask(client, Q, world["user"])
    await client.post("/api/v1/auth/logout", headers=world["user"])
    admin = await login(client, "admin")
    assert (await client.post("/api/v1/cache/clear", headers=admin)).json() == {"cleared": 1}
    await client.post("/api/v1/auth/logout", headers=admin)
    assert (await ask(client, Q, await login(client, "user")))["cache_status"] == "miss"


# -- jobs ------------------------------------------------------------------------------------------------------------
async def test_killed_worker_recovers_and_retry_is_bounded(client, deps, seeds, tmp_path):  # T-JOB-01, AC 12
    w = await make_world(client, deps, seeds, tmp_path)
    jid, _ = await submit_job(deps, "ingestion", {"repository_id": w["repo_id"], "dry_run": True})
    deps.queue.take()  # type: ignore[attr-defined]  the broker "lost" the message
    async with deps.sessions() as s:
        await s.execute(update(BackgroundJob).where(BackgroundJob.id == jid).values(status="running", attempts=1, heartbeat_at=dt.datetime.now(dt.UTC) - dt.timedelta(hours=1)))
        await s.commit()
    out = await reconcile(deps)
    assert out["recovered"] == 1
    await run_pending(deps)
    async with deps.sessions() as s:
        assert (await s.get(BackgroundJob, jid)).status == "succeeded"
        j2 = BackgroundJob(kind="ingestion", queue="ingest", status="running", attempts=3, max_attempts=3, heartbeat_at=dt.datetime.now(dt.UTC) - dt.timedelta(hours=1))
        s.add(j2)
        await s.commit()
        j2id = j2.id
    assert (await reconcile(deps))["failed"] == 1
    async with deps.sessions() as s:
        assert (await s.get(BackgroundJob, j2id)).status == "failed"


async def test_queued_row_missing_from_the_queue_is_re_enqueued(client, deps, seeds, tmp_path):
    deps.queue.down = True  # type: ignore[attr-defined]  Redis down: the job is recorded, not lost
    jid, created = await submit_job(deps, "ingestion_preview", {"repository_id": "none"})
    assert created and not deps.queue.items  # type: ignore[attr-defined]
    deps.queue.down = False  # type: ignore[attr-defined]
    assert (await reconcile(deps))["requeued"] == 1 and [i[1] for i in deps.queue.items] == [jid]  # type: ignore[attr-defined]


async def test_duplicate_submit_is_one_job_and_cancel_retry_api(client, deps, seeds, tmp_path):
    w = await make_world(client, deps, seeds, tmp_path)
    h = {**w["admin"], "Idempotency-Key": "same"}
    a = await client.post("/api/v1/ingestion/jobs", json={"repository_id": w["repo_id"]}, headers=h)
    b = await client.post("/api/v1/ingestion/jobs", json={"repository_id": w["repo_id"]}, headers=h)
    assert a.json()["job_id"] == b.json()["job_id"]
    jid = a.json()["job_id"]
    assert (await client.post(f"/api/v1/jobs/{jid}/cancel", headers=w["admin"])).json()["status"] == "cancelled"
    await run_pending(deps)
    assert (await client.get(f"/api/v1/jobs/{jid}")).json()["status"] == "cancelled"  # not run
    assert (await client.post(f"/api/v1/jobs/{jid}/retry", headers=w["admin"])).json()["status"] == "queued"
    await run_pending(deps)
    assert (await client.get(f"/api/v1/jobs/{jid}")).json()["status"] == "succeeded"
    assert len((await client.get("/api/v1/jobs")).json()) >= 3


async def test_transient_error_retries_are_bounded_and_permanent_ones_are_not_retried(deps):
    from app.domain.errors import ProviderError
    from app.jobs.registry import HANDLERS

    calls = {"n": 0}

    async def flaky(deps_, ctx, payload):
        calls["n"] += 1
        raise ProviderError("temporary", transient=payload["transient"])

    HANDLERS["flaky"] = flaky
    for transient, expected in ((True, 3), (False, 1)):
        calls["n"] = 0
        jid, _ = await submit_job(deps, "flaky", {"transient": transient})
        while deps.queue.items:  # type: ignore[attr-defined]
            await run_job(deps, deps.queue.take()[1])  # type: ignore[attr-defined]
        async with deps.sessions() as s:
            assert (await s.get(BackgroundJob, jid)).status == "failed"
        assert calls["n"] == expected
    del HANDLERS["flaky"]


# -- cleanup and rollback --------------------------------------------------------------------------------------------
async def test_cleanup_dry_run_keeps_rollback_target_and_referenced_versions(client, deps, seeds, tmp_path):
    deps.config.namespace_retention_days = 0
    w = await make_world(client, deps, seeds, tmp_path)
    admin = w["admin"]
    for _ in range(3):  # versions 2, 3, 4
        await client.post("/api/v1/ingestion/jobs", json={"repository_id": w["repo_id"]}, headers={**admin, "Idempotency-Key": f"k{_}"})
        await run_pending(deps)
    await client.post("/api/v1/auth/logout", headers=admin)
    u = await login(client, "user")
    await ask(client, Q, u)  # a run now refers to version 4
    admin = await login(client, "admin")
    pre = (await client.post("/api/v1/index/cleanup", json={}, headers=admin)).json()
    assert pre["dry_run"] is True
    deletes = {v["number"] for v in pre["delete_versions"]}
    kept = {v["number"]: v["kept_because"] for v in pre["kept"]}
    assert deletes == {1, 2} and kept == {3: "rollback target"}
    assert (await client.post("/api/v1/index/cleanup", json={"dry_run": False}, headers=admin)).json()["dry_run"] is True  # needs confirm too
    async with deps.sessions() as s:
        assert (await s.execute(select(IndexVersion).where(IndexVersion.status == "deleted"))).first() is None
    done = (await client.post("/api/v1/index/cleanup", json={"dry_run": False, "confirm": True}, headers=admin)).json()
    await run_pending(deps)
    assert (await client.get(f"/api/v1/jobs/{done['job_id']}")).json()["result"]["deleted_versions"] == 2
    async with deps.sessions() as s:
        by = {v.number: v for v in (await s.execute(select(IndexVersion))).scalars()}
        assert by[1].status == by[2].status == "deleted" and by[3].status == "retired" and by[4].status == "active"
        assert (await s.execute(select(ChunkRow).where(ChunkRow.index_version_id == by[1].id))).first() is None
        assert (await s.execute(select(ChunkRow).where(ChunkRow.index_version_id == by[4].id))).first() is not None
    assert await deps.vector.count(by[1].namespace) == 0 and await deps.vector.count(by[3].namespace) > 0
    # rollback to the retained version
    rb = await client.post(f"/api/v1/repositories/{w['repo_id']}/rollback", json={"index_version_id": by[3].id}, headers=admin)
    assert rb.status_code == 200
    assert (await client.post(f"/api/v1/repositories/{w['repo_id']}/rollback", json={"index_version_id": by[1].id}, headers=admin)).status_code == 409
    assert (await ask(client, Q, admin))["status"] in ("ok", "partial")
    async with deps.sessions() as s:
        assert (await s.execute(select(QueryRun).order_by(QueryRun.created_at.desc()))).scalars().first().index_version_id == by[3].id


async def test_restart_rebuilds_the_keyword_index_even_when_vectors_are_intact(deps, tmp_path):
    """Found live: with real Pinecone the counts matched, so the in-process keyword index stayed empty after a restart."""
    from app.ingestion.restore import restore_indexes  # noqa: PLC0415
    from tests.fixtures import make_repo  # noqa: PLC0415
    from tests.test_m11_ingestion import ingest, register  # noqa: PLC0415

    rid = await register(deps, make_repo(tmp_path / "repo"))
    await ingest(deps, rid)
    ns = next(iter(deps.lexical.ns))  # type: ignore[attr-defined]
    assert await deps.lexical.search(ns, "load_config", 3)
    deps.lexical.ns.clear()  # type: ignore[attr-defined]  a restart empties the in-process index; the vectors are untouched
    assert not await deps.lexical.search(ns, "load_config", 3)
    await restore_indexes(deps)
    assert await deps.lexical.search(ns, "load_config", 3)
