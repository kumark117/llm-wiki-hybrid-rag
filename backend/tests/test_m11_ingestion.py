"""M1.1: repository ingestion (T-ING-01..04, AC 1 and 2)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlalchemy import select, update

from app.adapters.fakes import FakeEmbedding
from app.db.models import (
    BackgroundJob,
    ChunkRow,
    GoldenDataset,
    GoldenDatasetItem,
    GoldenDatasetVersion,
    IndexVersion,
    Repository,
)
from app.ingestion import pipeline
from app.ingestion.chunker import chunk_text
from app.ingestion.scanner import Profile, check_root_allowed, scan
from app.ingestion.secrets import redact_text, scan_text
from app.jobs.service import submit_job
from app.jobs.worker import run_pending
from tests.conftest import login
from tests.fixtures import AUTH_PY, FAKE_AWS, FAKE_KEY, FAKE_PASSWORD, make_repo


@pytest.fixture
def repo_dir(tmp_path: Path) -> Path:
    return make_repo(tmp_path / "repo")


async def register(deps, root: Path) -> str:
    async with deps.sessions() as s:
        r = Repository(name="demo", root_path=str(root))
        s.add(r)
        await s.commit()
        return r.id


async def ingest(deps, repo_id: str, *, dry: bool = False, key: str | None = None) -> tuple[str, BackgroundJob]:
    jid, _ = await submit_job(deps, "ingestion_preview" if dry else "ingestion", {"repository_id": repo_id, "dry_run": dry}, idempotency_key=key)
    await run_pending(deps)
    async with deps.sessions() as s:
        job = await s.get(BackgroundJob, jid)
        assert job is not None
        return jid, job


# -- scanner ---------------------------------------------------------------------------------------------------------
def test_scan_applies_exclusions(repo_dir: Path):
    res = scan(repo_dir, Profile(max_file_bytes=100_000))
    kept = {f.path for f in res.files}
    reasons = dict(res.skipped)
    assert {"src/auth.py", "src/config.py", "web/api.ts", "README.md", "docs/a.md"} <= kept
    assert not any(p.startswith("node_modules") for p in kept | set(reasons))  # excluded directory never walked
    assert reasons[".env"] == "excluded_pattern" and reasons["server.key"] == "excluded_pattern"
    assert reasons["src/blob.py"] == "binary" and reasons["src/huge.py"] == "too_large"
    if "src/link.py" in reasons or "src/link.py" in kept:  # symlink creation may be unavailable on Windows
        assert reasons.get("src/link.py") == "symlink_outside_root"


def test_root_must_be_inside_allowed(tmp_path: Path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    assert check_root_allowed(str(tmp_path / "a"), str(tmp_path)) == (tmp_path / "a").resolve()
    with pytest.raises(Exception, match="outside"):
        check_root_allowed(str(tmp_path / "a"), str(tmp_path / "b"))
    with pytest.raises(Exception, match="does not exist"):
        check_root_allowed(str(tmp_path / "nope"), "")


# -- chunker (CE-01/02) ----------------------------------------------------------------------------------------------
def test_chunk_snapshots():
    chunks = chunk_text("src/auth.py", AUTH_PY, "python")
    titles = [(c.title, c.line_start, c.line_end) for c in chunks]
    assert titles[0][0].endswith("(header)") and ("hash_password", 7, 9) in titles
    assert [t for t, *_ in titles if t.startswith("SessionStore")]
    md = chunk_text("README.md", "# A\n\ntext a\n\n## B\n\ntext b\n", "markdown")
    assert [c.title for c in md] == ["A", "A > B"] and md[1].line_start == 5
    ts = chunk_text("web/api.ts", "export function f() {\n  return 1;\n}\nexport class C {}\n", "typescript")
    assert [c.title for c in ts] == ["f", "C"]


def test_big_function_is_split_at_line_boundaries():
    body = "\n".join(f"    x{i} = {i}" for i in range(600))
    chunks = chunk_text("big.py", "def big():\n" + body + "\n", "python")
    assert len(chunks) > 1 and all("(part" in c.title for c in chunks)
    assert chunks[0].line_start == 1 and chunks[-1].line_end == 601
    assert all(a.line_end + 1 == b.line_start for a, b in zip(chunks, chunks[1:], strict=False))


# -- secrets (SEC-002) -----------------------------------------------------------------------------------------------
def test_secret_scan_reports_lines_not_values():
    text = f'a = 1\nkey = "{FAKE_AWS}"\npassword = "{FAKE_PASSWORD}"\n'
    f = scan_text(text)
    assert {(x.rule, x.line) for x in f} >= {("aws_access_key", 2), ("assigned_secret", 3)}
    clean, _, skip = redact_text(text)
    assert not skip and FAKE_AWS not in clean and FAKE_PASSWORD not in clean and "a = 1" in clean
    assert redact_text("-----BEGIN RSA PRIVATE KEY-----\nxx")[2] is True


# -- pipeline --------------------------------------------------------------------------------------------------------
async def test_ingestion_activates_index_with_traceable_chunks(deps, repo_dir):
    rid = await register(deps, repo_dir)
    _, job = await ingest(deps, rid)
    assert job.status == "succeeded", job.error
    async with deps.sessions() as s:
        repo = await s.get(Repository, rid)
        iv = await s.get(IndexVersion, repo.active_index_version_id)
        rows = list((await s.execute(select(ChunkRow).where(ChunkRow.index_version_id == iv.id))).scalars())
    assert iv.status == "active" and iv.namespace.startswith("repo-") and len(rows) == await deps.vector.count(iv.namespace) > 5
    for r in rows:  # T-ING-02
        assert r.path and r.title and r.line_start >= 1 and r.line_end >= r.line_start and len(r.content_hash) == 64
        assert r.header.startswith("repo: demo | path: ")
    assert {"src/auth.py", "web/api.ts", "README.md"} <= {r.path for r in rows}
    assert job.result["files_skipped"] > 0 and job.result["embeddings_generated"] > 0 and job.progress == 1.0


async def test_second_run_makes_no_embedding_calls(deps, repo_dir):  # T-ING-01
    rid = await register(deps, repo_dir)
    await ingest(deps, rid)
    emb: FakeEmbedding = deps.embedder  # type: ignore[assignment]
    calls, texts = emb.calls, emb.texts_embedded
    _, job2 = await ingest(deps, rid)
    assert job2.status == "succeeded" and emb.calls == calls and emb.texts_embedded == texts
    assert job2.result["embeddings_generated"] == 0 and job2.result["embeddings_reused"] > 0
    async with deps.sessions() as s:
        versions = (await s.execute(select(IndexVersion).order_by(IndexVersion.number))).scalars().all()
    assert [v.status for v in versions] == ["retired", "active"]  # fresh namespace each full run, one active


async def test_changed_file_embeds_only_changed_chunks(deps, repo_dir):
    rid = await register(deps, repo_dir)
    await ingest(deps, rid)
    emb: FakeEmbedding = deps.embedder  # type: ignore[assignment]
    before = emb.texts_embedded
    (repo_dir / "web" / "api.ts").write_text("export function brandNew(): number { return 42; }\n", encoding="utf-8")
    _, job = await ingest(deps, rid)
    assert 0 < emb.texts_embedded - before <= 2 and job.result["chunks_changed"] + job.result["chunks_added"] >= 1
    assert job.result["chunks_removed"] >= 2


async def test_failed_run_leaves_active_index_unchanged(deps, repo_dir):  # T-ING-03
    rid = await register(deps, repo_dir)
    await ingest(deps, rid)
    async with deps.sessions() as s:
        active_before = (await s.get(Repository, rid)).active_index_version_id
    (repo_dir / "web" / "new.ts").write_text("export const changedForCacheMiss = 1;\n", encoding="utf-8")
    deps.embedder.fail = True  # type: ignore[attr-defined]
    _, job = await ingest(deps, rid)
    assert job.status == "failed" and job.attempts == 3  # transient errors retry, bounded
    async with deps.sessions() as s:
        assert (await s.get(Repository, rid)).active_index_version_id == active_before
        failed = (await s.execute(select(IndexVersion).where(IndexVersion.status == "failed"))).scalars().all()
        assert len(failed) == 3
        for f in failed:
            assert (await s.execute(select(ChunkRow).where(ChunkRow.index_version_id == f.id))).first() is None
            assert await deps.vector.count(f.namespace) == 0
    assert await deps.vector.count(await _ns(deps, active_before)) > 0  # old index still serves


async def _ns(deps, version_id):
    async with deps.sessions() as s:
        return (await s.get(IndexVersion, version_id)).namespace


async def test_cancelled_run_leaves_active_index_unchanged(deps, repo_dir):
    rid = await register(deps, repo_dir)
    await ingest(deps, rid)
    (repo_dir / "web" / "new2.ts").write_text("export const another = 2;\n", encoding="utf-8")
    original = deps.embedder.embed
    jid_holder: dict[str, str] = {}

    async def cancelling_embed(texts, *, kind="document"):
        async with deps.sessions() as s:
            await s.execute(update(BackgroundJob).where(BackgroundJob.id == jid_holder["id"]).values(cancel_requested=True))
            await s.commit()
        return await original(texts, kind=kind)

    deps.embedder.embed = cancelling_embed  # type: ignore[method-assign]
    jid, _ = await submit_job(deps, "ingestion", {"repository_id": rid})
    jid_holder["id"] = jid
    await run_pending(deps)
    async with deps.sessions() as s:
        assert (await s.get(BackgroundJob, jid)).status == "cancelled"
        assert (await s.execute(select(IndexVersion).where(IndexVersion.status == "active"))).scalars().all().__len__() == 1


async def test_dry_run_writes_nothing(deps, repo_dir):
    rid = await register(deps, repo_dir)
    _, job = await ingest(deps, rid, dry=True)
    assert job.status == "succeeded" and job.result["chunks_added"] > 0 and job.result["dry_run"] is True
    assert deps.embedder.calls == 0  # type: ignore[attr-defined]
    async with deps.sessions() as s:
        assert (await s.execute(select(IndexVersion))).first() is None


async def test_planted_secrets_and_excluded_files_reach_nothing(deps, repo_dir, caplog):  # T-ING-04
    from app.observability.logging import setup_logging

    setup_logging(deps.redactor, deps.log_buffer)
    rid = await register(deps, repo_dir)
    _, job = await ingest(deps, rid)
    async with deps.sessions() as s:
        rows = list((await s.execute(select(ChunkRow))).scalars())
    blob = json.dumps([[r.text, r.header, r.path] for r in rows])
    for secret in (FAKE_AWS, FAKE_PASSWORD, FAKE_KEY, "BEGIN PRIVATE KEY"):
        assert secret not in blob
    assert not any(r.path in (".env", "server.key") or r.path.startswith("node_modules") for r in rows)
    assert job.result["secret_findings"].get("aws_access_key", 0) >= 1
    vec_meta = json.dumps([m for ns in deps.vector.ns.values() for _, m in ns.values()])  # type: ignore[attr-defined]
    assert FAKE_AWS not in vec_meta and FAKE_KEY not in vec_meta
    logs = json.dumps(list(deps.log_buffer.items), default=str)
    assert FAKE_AWS not in logs and FAKE_PASSWORD not in logs
    from app.db.models import IngestionJobEvent
    async with deps.sessions() as s:
        events = json.dumps([e.details for e in (await s.execute(select(IngestionJobEvent))).scalars()])
    assert FAKE_AWS not in events and "aws_access_key" in events  # rule + line reported, never the value


async def test_golden_data_is_never_indexed(deps, repo_dir):
    answer = "Passwords are hashed with sha256 and a salt inside auth.py using the hash_password function."
    (repo_dir / "docs" / "copied.md").write_text(f"# Notes\n\nSome text. {answer}\n", encoding="utf-8")
    (repo_dir / "golden").mkdir()
    (repo_dir / "golden" / "records.jsonl").write_text("{}", encoding="utf-8")
    async with deps.sessions() as s:
        ds = GoldenDataset(name="g")
        s.add(ds)
        await s.flush()
        v = GoldenDatasetVersion(dataset_id=ds.id, number=1)
        s.add(v)
        await s.flush()
        s.add(GoldenDatasetItem(version_id=v.id, record_id="r1", question="q", reference_answer=answer))
        await s.commit()
    rid = await register(deps, repo_dir)
    _, job = await ingest(deps, rid)
    async with deps.sessions() as s:
        paths = {r.path for r in (await s.execute(select(ChunkRow))).scalars()}
    assert "docs/copied.md" not in paths and "golden/records.jsonl" not in paths
    assert job.result["secret_findings"].get("golden_answer", 0) == 1


async def test_one_bad_file_gives_partial_success(deps, repo_dir, monkeypatch):  # ING-010
    real = pipeline.prepare_file

    def flaky(repo_name, path, text, language, guard):
        if path == "web/api.ts":
            raise ValueError("parser blew up")
        return real(repo_name, path, text, language, guard)

    monkeypatch.setattr(pipeline, "prepare_file", flaky)
    rid = await register(deps, repo_dir)
    _, job = await ingest(deps, rid)
    assert job.status == "partially_succeeded" and job.result["failed"] == [{"path": "web/api.ts", "error": "ValueError"}]


# -- API -------------------------------------------------------------------------------------------------------------
async def test_ingestion_api_roles_idempotency_and_status(client, deps, repo_dir):
    admin = await login(client, "admin")
    r = await client.post("/api/v1/repositories", json={"name": "demo", "root_path": str(repo_dir)}, headers=admin)
    assert r.status_code == 201
    rid = r.json()["id"]
    bad = await client.post("/api/v1/repositories", json={"name": "x", "root_path": str(repo_dir / "missing")}, headers=admin)
    assert bad.status_code == 422
    h = {**admin, "Idempotency-Key": "k1"}
    a = await client.post("/api/v1/ingestion/jobs", json={"repository_id": rid}, headers=h)
    b = await client.post("/api/v1/ingestion/jobs", json={"repository_id": rid}, headers=h)
    assert a.status_code == 202 and a.json()["job_id"] == b.json()["job_id"] and b.json()["created"] is False
    await run_pending(deps)
    st = (await client.get(f"/api/v1/jobs/{a.json()['job_id']}")).json()
    assert st["status"] == "succeeded" and st["result"]["chunks_total"] > 0
    events = (await client.get(f"/api/v1/jobs/{a.json()['job_id']}/events")).json()
    assert [e["stage"] for e in events][:2] == ["scan", "chunk"] and events[-1]["stage"] == "activate"
    repos = (await client.get("/api/v1/repositories")).json()
    assert repos[0]["active_index"]["number"] == 1
    # a normal user cannot do admin things
    await client.post("/api/v1/auth/logout", headers=admin)
    user = await login(client, "user")
    assert (await client.post("/api/v1/ingestion/jobs", json={"repository_id": rid}, headers=user)).status_code == 403
    assert (await client.get("/api/v1/repositories")).status_code == 403


async def test_settings_are_validated_and_versioned(client, deps):
    admin = await login(client, "admin")
    fp0 = (await client.get("/api/v1/settings")).json()["fingerprint"]
    ok = await client.put("/api/v1/settings", json={"changes": {"evidence_tokens": 4000}, "reason": "try 4k"}, headers=admin)
    assert ok.status_code == 200 and ok.json()["fingerprint"] != fp0 and deps.config.evidence_tokens == 4000
    assert (await client.put("/api/v1/settings", json={"changes": {"nope": 1}}, headers=admin)).status_code == 422
    assert (await client.put("/api/v1/settings", json={"changes": {"evidence_tokens": "many"}}, headers=admin)).status_code == 422
    pend = await client.put("/api/v1/settings", json={"changes": {"embedding_dimension": 512}}, headers=admin)
    assert pend.json()["pending"] is True and deps.config.embedding_dimension == 1024
