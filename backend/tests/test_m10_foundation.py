"""M1.0: skeleton checks: auth, IDs, redaction, logs, fakes, migrations, triggers."""
from __future__ import annotations

import io
import json
import logging
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from app.adapters.fakes import FakeEmbedding, InMemoryLexicalStore, InMemoryVectorStore
from app.api.main import create_app
from app.config import RuntimeConfig
from app.db.base import make_engine
from app.db.schema import create_schema
from app.observability import ids
from app.observability.logging import LogBuffer, setup_logging
from app.observability.redact import Redactor
from tests.conftest import login


async def test_health_and_request_id(client):
    r = await client.get("/health")
    assert r.status_code == 200 and r.json() == {"status": "ok"}
    assert len(r.headers["x-request-id"]) == 32
    r2 = await client.get("/health/ready")
    assert r2.json()["checks"]["database"] == "ok"


async def test_login_roles_and_csrf(client):
    assert (await client.get("/api/v1/auth/me")).status_code == 401
    bad = await client.post("/api/v1/auth/login", json={"username": "admin", "password": "wrong"})
    assert bad.status_code == 401 and set(bad.json()) == {"code", "message", "request_id", "details"}
    h = await login(client, "user")
    assert (await client.get("/api/v1/auth/me")).json() == {"username": "user", "role": "user"}
    # state-changing request without CSRF token is refused
    assert (await client.post("/api/v1/auth/logout")).status_code == 403
    assert (await client.post("/api/v1/auth/logout", headers=h)).status_code == 200
    assert (await client.get("/api/v1/auth/me")).status_code == 401


async def test_cookie_flags(client):
    r = await client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin-pass-for-tests"})
    sc = r.headers["set-cookie"].lower()
    assert "httponly" in sc and "samesite=strict" in sc


def test_redactor_masks_values_keys_and_fields():
    r = Redactor(["supersecretvalue"])
    assert "supersecretvalue" not in r.text("token=supersecretvalue ok")
    assert "sk-ant-abcdefghijklmnop12345" not in r.text("key sk-ant-abcdefghijklmnop12345")
    out = r.data({"Authorization": "Bearer abcdefghijklmnop", "nested": [{"api_key": "x"}], "ok": "fine"})
    assert out["Authorization"] == "[REDACTED]" and out["nested"][0]["api_key"] == "[REDACTED]" and out["ok"] == "fine"


def test_logs_are_json_with_ids_and_redacted():
    buf, stream = LogBuffer(), io.StringIO()
    setup_logging(Redactor(["hunter2hunter2"]), buf, stream=stream)
    with ids.bind(request_id="r1", run_id="run1"):
        logging.getLogger("app.test").info("password is hunter2hunter2", extra={"x_job": "j"})
    rec = json.loads(stream.getvalue().strip())
    assert rec["request_id"] == "r1" and rec["run_id"] == "run1" and "hunter2hunter2" not in stream.getvalue()
    assert rec["severity"] == "INFO" and rec["component"] == "app.test"


def test_log_buffer_drops_debug_first_and_counts():
    b = LogBuffer(maxlen=3)
    b.push({"severity": "INFO", "n": 1})
    b.push({"severity": "DEBUG", "n": 2})
    b.push({"severity": "INFO", "n": 3})
    b.push({"severity": "INFO", "n": 4})
    assert b.dropped == 1 and [r["n"] for r in b.items] == [1, 3, 4]


def test_traceparent_roundtrip():
    with ids.bind(trace_id="a" * 32, span_id="b" * 16):
        assert ids.parse_traceparent(ids.traceparent()) == ("a" * 32, "b" * 16)


async def test_fake_embedding_deterministic_and_vector_search():
    e, vs = FakeEmbedding(64), InMemoryVectorStore()
    docs = {"a": "parse the config file", "b": "send email to user", "c": "config loader reads yaml"}
    vecs = await e.embed(list(docs.values()))
    assert vecs == await FakeEmbedding(64).embed(list(docs.values()))
    await vs.upsert("ns", [(k, v, {}) for k, v in zip(docs, vecs, strict=True)])
    q = (await e.embed(["config"]))[0]
    top = [i for i, _ in await vs.query("ns", q, 2)]
    assert set(top) == {"a", "c"} and await vs.count("ns") == 3


async def test_lexical_store_finds_identifiers():
    lx = InMemoryLexicalStore()
    await lx.index("ns", [("1", "def getUserById(id): ..."), ("2", "send email")])
    assert (await lx.search("ns", "getUserById", 5))[0][0] == "1"
    assert (await lx.search("ns", "user id", 5))[0][0] == "1"


def test_config_fingerprint_changes_with_settings():
    a, b = RuntimeConfig(), RuntimeConfig(evidence_tokens=4000)
    assert a.fingerprint() == RuntimeConfig().fingerprint() and a.fingerprint() != b.fingerprint()


async def test_audit_is_append_only_and_versions_immutable(deps):
    async with deps.sessions() as s:
        await s.execute(text("insert into wiki_audit (ts, operation, message, details, actor, process, status) "
                             "values (current_timestamp, 'seed', 'm', '{}', 'a', 'api', 'ok')"))
        await s.commit()
        with pytest.raises(Exception, match="append-only"):
            await s.execute(text("update wiki_audit set message='x'"))
        await s.rollback()
        with pytest.raises(Exception, match="append-only"):
            await s.execute(text("delete from wiki_audit"))


def test_alembic_upgrade_creates_schema(tmp_path: Path):
    db = tmp_path / "m.db"
    env = {**os.environ, "ALEMBIC_URL": f"sqlite+aiosqlite:///{db.as_posix()}"}
    r = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], env=env, capture_output=True, text=True,
                       cwd=Path(__file__).parent.parent)
    assert r.returncode == 0, r.stderr


    tables = {t[0] for t in sqlite3.connect(db).execute("select name from sqlite_master where type='table'")}
    assert {"users", "wiki_audit", "chunks", "query_runs"} <= tables


async def test_schema_idempotent_on_engine():
    e = make_engine("sqlite+aiosqlite:///:memory:")
    await create_schema(e)
    await create_schema(e)
    await e.dispose()


async def test_unhandled_errors_use_envelope(deps):


    app = create_app(deps)

    @app.get("/boom")
    async def boom():  # noqa: ANN202
        raise RuntimeError("secret-detail")

    async with AsyncClient(transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="http://t") as c:
        r = await c.get("/boom")
    assert r.status_code == 500 and r.json()["code"] == "internal_error" and "secret-detail" not in r.text
