"""M2.3: logs, traces, metrics, retention, hardening (T-OBS-01, T-SEC-01, T-SEC-02; AC 4, 13, 14, 15)."""
from __future__ import annotations

import datetime as dt
import json
import logging

import pytest
from pydantic import SecretStr
from sqlalchemy import select

from app.api.main import create_app
from app.db.models import LogEvent, SpanRow
from app.jobs.worker import run_pending
from app.observability import sink
from app.observability.logging import LogBuffer, setup_logging
from tests.conftest import login
from tests.helpers import ask, make_world
from tests.test_m12_wiki import seeds  # noqa: F401

Q = "How are passwords hashed in auth?"
MARKER = "MARKER-SECRET-9f3a77c1d2e8"


@pytest.fixture
async def world(client, deps, seeds, tmp_path):  # noqa: F811
    setup_logging(deps.redactor, deps.log_buffer)
    return await make_world(client, deps, seeds, tmp_path)


async def test_one_query_and_one_job_can_be_followed_by_their_ids(client, deps, world):  # T-OBS-01, AC 13
    admin = world["admin"]
    trace = "ab" * 16
    tp = {"traceparent": f"00-{trace}-{'cd' * 8}-01"}
    r = await client.post("/api/v1/ingestion/jobs", json={"repository_id": world["repo_id"]}, headers={**admin, **tp, "Idempotency-Key": "t1"})
    request_id = r.headers["x-request-id"]
    job_id = r.json()["job_id"]
    await run_pending(deps)
    await sink.flush(deps)
    async with deps.sessions() as s:
        req_logs = (await s.execute(select(LogEvent).where(LogEvent.request_id == request_id))).scalars().all()
        job_logs = (await s.execute(select(LogEvent).where(LogEvent.job_id == job_id))).scalars().all()
        job_spans = (await s.execute(select(SpanRow).where(SpanRow.job_id == job_id))).scalars().all()
    assert req_logs and req_logs[0].trace_id == trace  # the API request adopted the caller's trace
    assert job_logs or job_spans
    assert {sp.name for sp in job_spans} >= {"job:ingestion", "ingestion.scan"} and {sp.trace_id for sp in job_spans} == {trace}  # API -> queue -> worker
    tree = (await client.get(f"/api/v1/observability/traces/{trace}")).json()
    assert tree["spans"] >= 3 and any(n["name"] == "job:ingestion" for n in _flat(tree["tree"]))
    # a query: run_id links the UI action to the trace, spans and logs
    res = await ask(client, Q, admin)
    run = (await client.get(f"/api/v1/observability/runs/{res['run_id']}")).json()
    names = [st["name"] for st in run["stages"]]
    assert {"rag.query", "rag.retrieve_repo", "rag.retrieve_wiki", "rag.rerank", "rag.generate", "model.answer"} <= set(names)
    assert run["context_summary"]["candidates"] > 0 and run["trace_id"] and run["request_id"]
    model_span = next(sp for sp in _flat(run["spans"]) if sp["name"] == "model.answer")
    assert model_span["attributes"]["model"] == deps.config.answer_model and model_span["attributes"]["effort"] == "low" and "input_tokens" in model_span["attributes"]
    assert run["logs"] is not None
    byrun = (await client.get("/api/v1/observability/logs", params={"run_id": res["run_id"]})).json()
    assert all(x["run_id"] == res["run_id"] for x in byrun)


def _flat(nodes):
    for n in nodes:
        yield n
        yield from _flat(n["children"])


async def test_user_sees_only_stages_of_their_own_runs(client, deps, world):  # OBS-005
    await client.post("/api/v1/auth/logout", headers=world["admin"])
    u = await login(client, "user")
    r = await ask(client, Q, u)
    mine = (await client.get(f"/api/v1/observability/runs/{r['run_id']}")).json()
    assert mine["stages"] and "logs" not in mine and "spans" not in mine
    tr = (await client.get(f"/api/v1/observability/traces/{mine['trace_id']}")).json()
    assert all(n["attributes"] == {} for n in _flat(tr["tree"]))  # no attributes for users
    assert (await client.get("/api/v1/observability/logs")).status_code == 403
    assert (await client.get("/api/v1/observability/metrics")).status_code == 403
    await client.post("/api/v1/auth/logout", headers=u)
    admin = await login(client, "admin")
    other = await ask(client, Q, admin)
    await client.post("/api/v1/auth/logout", headers=admin)
    u = await login(client, "user")
    assert (await client.get(f"/api/v1/observability/runs/{other['run_id']}")).status_code == 403
    assert (await client.get(f"/api/v1/observability/traces/{(await _trace_of(deps, other['run_id']))}")).status_code == 403


async def _trace_of(deps, run_id):
    from app.db.models import QueryRun
    async with deps.sessions() as s:
        return (await s.get(QueryRun, run_id)).trace_id


async def test_log_filters(client, deps, world):  # OBS-005
    admin = world["admin"]
    await ask(client, Q, admin)
    logging.getLogger("app.test").error("synthetic failure xyz")
    errs = (await client.get("/api/v1/observability/logs", params={"severity": "ERROR"})).json()
    assert any("synthetic failure xyz" in x["message"] for x in errs) and all(x["severity"] == "ERROR" for x in errs)
    assert (await client.get("/api/v1/observability/logs", params={"q": "synthetic failure"})).json()
    assert (await client.get("/api/v1/observability/logs", params={"component": "app.api", "since_minutes": 5})).json()
    assert (await client.get("/api/v1/observability/logs", params={"component": "nope"})).json() == []


async def test_metrics_cards(client, deps, world):  # OBS-009
    deps.config.cache_enabled = True
    admin = world["admin"]
    await ask(client, Q, admin)
    await ask(client, Q, admin)  # hit
    m = (await client.get("/api/v1/observability/metrics")).json()
    assert m["latency_ms"]["rag.query"]["count"] >= 2 and m["latency_ms"]["rag.query"]["p95"] >= m["latency_ms"]["rag.query"]["p50"] > 0
    assert m["queries"]["count"] >= 2 and m["cache"]["hit"] == 1 and m["cache"]["hit_rate"] == pytest.approx(0.5)
    assert m["tokens"]["input"] > 0 and m["cost_usd"] >= 0 and "succeeded" in m["jobs"]
    d = (await client.get("/api/v1/dashboard")).json()
    assert d["index"]["number"] >= 1 and d["wiki"]["live"] >= 3 and d["queries"] >= 2


def test_percentile():
    assert sink.percentile([1, 2, 3, 4], 0.5) == 2.5 and sink.percentile([], 0.5) is None and sink.percentile([5], 0.95) == 5


async def test_retention_prunes_old_logs_and_spans(deps):
    old = dt.datetime.now(dt.UTC) - dt.timedelta(days=40)
    mid = dt.datetime.now(dt.UTC) - dt.timedelta(days=10)
    async with deps.sessions() as s:
        s.add_all([LogEvent(ts=old, severity="INFO", component="x", message="old"), LogEvent(ts=mid, severity="INFO", component="x", message="mid"),
                   LogEvent(ts=dt.datetime.now(dt.UTC), severity="INFO", component="x", message="new"),
                   SpanRow(id="s1", trace_id="t", name="a", started_at=old, duration_ms=1), SpanRow(id="s2", trace_id="t", name="b", started_at=mid, duration_ms=1)])
        await s.commit()
    out = await sink.prune(deps)
    assert out == {"logs": 2, "spans": 1}
    async with deps.sessions() as s:
        assert [x.message for x in (await s.execute(select(LogEvent))).scalars()] == ["new"] and [x.id for x in (await s.execute(select(SpanRow))).scalars()] == ["s2"]


def test_log_buffer_listeners_receive_records_and_bad_listeners_are_removed():
    b = LogBuffer()
    got = []
    b.listeners += [got.append, lambda r: 1 / 0]
    b.push({"severity": "INFO", "message": "x"})
    assert got == [{"severity": "INFO", "message": "x"}] and len(b.listeners) == 1


async def test_debug_capture_is_off_by_default_expires_and_shows_a_banner(client, deps, world):
    admin = world["admin"]
    assert (await client.get("/api/v1/observability/status")).json()["debug_capture"] is False
    await ask(client, "secret-ish question text", admin)
    await sink.flush(deps)
    async with deps.sessions() as s:
        assert not any("question" in sp.attributes for sp in (await s.execute(select(SpanRow))).scalars())
    assert (await client.post("/api/v1/observability/debug", json={"minutes": 5}, headers=admin)).json()["capturing"] is True
    assert (await client.get("/api/v1/observability/status")).json()["debug_capture"] is True
    await ask(client, "visible while capturing", admin)
    await sink.flush(deps)
    async with deps.sessions() as s:
        assert any(sp.attributes.get("question") == "visible while capturing" for sp in (await s.execute(select(SpanRow))).scalars())
    deps.tracer.capture_until = dt.datetime.now(dt.UTC) - dt.timedelta(seconds=1)  # expired
    assert (await client.get("/api/v1/observability/status")).json()["debug_capture"] is False


# -- security --------------------------------------------------------------------------------------------------------
async def test_a_marker_secret_appears_in_no_response_log_span_or_audit_row(client, deps, world):  # T-SEC-01, AC 14, 17
    deps.settings.app_anthropic_api_key = SecretStr(MARKER)
    deps.redactor.add(MARKER)
    admin = world["admin"]
    log = logging.getLogger("app.secrets_test")
    log.error(f"provider rejected key {MARKER}", extra={"x_authorization": f"Bearer {MARKER}", "x_detail": {"api_key": MARKER}})
    async with deps.tracer.span("probe", "test", token=MARKER, note=f"contains {MARKER}"):
        pass
    r = await ask(client, f"What about {MARKER}?", admin)
    bodies = [r]
    for path in ("/settings", "/dashboard", "/observability/metrics", "/observability/logs", "/wiki", "/wiki/documents", "/wiki/audit", "/jobs",
                 "/repositories", "/evaluations/runs", "/evaluations/golden-datasets", f"/query/{r['run_id']}", f"/observability/runs/{r['run_id']}"):
        resp = await client.get(f"/api/v1{path}")
        assert resp.status_code == 200, path
        bodies.append(resp.json())
    assert MARKER not in json.dumps(bodies, default=str).replace(f"What about {MARKER}?", "")  # the user's own question text is echoed back to them only
    await sink.flush(deps)
    async with deps.sessions() as s:
        logs = json.dumps([[x.message, x.data] for x in (await s.execute(select(LogEvent))).scalars()])
        spans = json.dumps([sp.attributes for sp in (await s.execute(select(SpanRow))).scalars()])
    assert MARKER not in logs and MARKER not in spans and "[REDACTED]" in logs
    assert MARKER not in json.dumps(deps.settings.model_dump(mode="json"), default=str)  # SecretStr never serialises its value


ADMIN_ONLY_NOTE = "routes whose dependency chain contains role_required are admin-only"


def _api_routes(app):
    """(path, APIRoute) for every endpoint, looking inside the included routers of this FastAPI version."""
    for r in app.routes:
        if type(r).__name__ == "_IncludedRouter":
            for sub in r.original_router.routes:
                yield r.include_context.prefix + sub.path, sub
        elif hasattr(r, "dependant"):
            yield r.path, r


def _routes(app):
    for path, r in _api_routes(app):
        if path.startswith("/api/v1") or path in ("/health", "/health/ready"):
            for m in r.methods - {"HEAD", "OPTIONS"}:
                chain = []
                stack = list(r.dependant.dependencies)
                while stack:
                    d = stack.pop()
                    chain.append(getattr(d.call, "__qualname__", ""))
                    stack.extend(d.dependencies)
                yield m, path, any("role_required" in q for q in chain), any(q.endswith("current_user") or "_auth" in q for q in chain)


async def test_every_endpoint_as_anonymous_user_other_user_and_admin(client, deps):  # T-SEC-02, AC 14
    app = client._transport.app
    fill = lambda p: p.replace("{", "x").replace("}", "")  # noqa: E731
    public = {"/health", "/health/ready", "/api/v1/auth/login"}
    table = list(_routes(app))
    assert len(table) > 60
    for method, path, admin_only, authed in table:
        if path in public:
            continue
        url = fill(path)
        anon = await client.request(method, url, json={} if method != "GET" else None)
        assert anon.status_code == 401, (method, path, anon.status_code)
    user_h = await login(client, "user")
    for method, path, admin_only, authed in table:
        if path in public or path in ("/api/v1/auth/logout", "/api/v1/observability/events"):
            continue
        r = await client.request(method, fill(path), json={}, headers=user_h)
        if admin_only:
            assert r.status_code == 403, ("user must be refused", method, path, r.status_code)
        else:
            assert r.status_code not in (401, 403) or "Not your" in r.text or r.status_code == 403, (method, path, r.status_code)
    await client.post("/api/v1/auth/logout", headers=user_h)
    admin_h = await login(client, "admin")
    for method, path, admin_only, authed in table:
        if path in public or path in ("/api/v1/auth/logout", "/api/v1/observability/events") or "{" in path and False:
            continue
        r = await client.request(method, fill(path), json={}, headers=admin_h)
        assert r.status_code not in (401, 403), ("admin was refused", method, path, r.status_code)
    # CSRF: a state-changing call without the token is refused even for an admin
    assert (await client.post("/api/v1/cache/clear")).status_code == 403


async def test_security_headers_size_limit_and_cors(client, deps):
    r = await client.get("/health")
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["x-frame-options"] == "DENY" and "referrer-policy" in r.headers
    assert "default-src" in r.headers["content-security-policy"]
    big = await client.post("/api/v1/auth/login", content="x" * (6 * 1024 * 1024), headers={"content-type": "application/json"})
    assert big.status_code == 413 and big.json()["code"] == "payload_too_large"
    pre = await client.options("/api/v1/query", headers={"origin": "http://evil.example", "access-control-request-method": "POST"})
    assert "access-control-allow-origin" not in pre.headers
    ok = await client.options("/api/v1/query", headers={"origin": "http://127.0.0.1:3000", "access-control-request-method": "POST"})
    assert ok.headers["access-control-allow-origin"] == "http://127.0.0.1:3000"


async def test_api_binds_to_loopback_by_default(deps):
    assert deps.settings.host == "127.0.0.1"
    assert "0.0.0.0" not in open("../docker-compose.yml", encoding="utf-8").read().replace("127.0.0.1:", "")
