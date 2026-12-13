"""M1.2: Wiki create/seed/edit/publish/index, links and backlinks, wiki_audit (T-WIKI-01, 02, 03, 07, 09; AC 3, 5)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlalchemy import select, text

from app.db.models import ChunkRow, WikiAudit, WikiDocument, WikiSpace
from app.jobs.worker import run_pending
from tests.conftest import login
from tests.fixtures import FAKE_AWS

README = "# Demo Readme\n\nA demo project.\n\n## Install\n\nRun the installer. See [[design-spec]] for the design.\n"
REQS = "# Requirements\n\nThe system shall answer questions.\n\n## Roles\n\nAdmins and users.\n"
DESIGN = "# Design\n\n## Summary\nHybrid retrieval over code and wiki. More detail follows.\n\n## Parts\n\nTwo agents. Links to [[readme]] and [[ghost-page]].\n"


@pytest.fixture
def seeds(tmp_path: Path) -> list[str]:
    paths = []
    for name, body in (("README.md", README), ("requirements.spec.md", REQS), ("design.spec.md", DESIGN)):
        (tmp_path / name).write_text(body, encoding="utf-8")
        paths.append(str(tmp_path / name))
    return paths


async def seeded(client, deps, seeds):
    admin = await login(client, "admin")
    r = await client.post("/api/v1/wiki", json={"name": "W", "seed_paths": seeds}, headers=admin)
    assert r.status_code == 201, r.text
    await run_pending(deps)
    return admin


async def docs(client):
    return {d["slug"]: d for d in (await client.get("/api/v1/wiki/documents")).json()}


async def test_seed_creates_three_published_searchable_pages(client, deps, seeds):  # T-WIKI-01, AC 3
    await seeded(client, deps, seeds)
    d = await docs(client)
    assert set(d) == {"readme", "requirements-spec", "design-spec"} and all(x["live"] and x["origin"] == "seeded" for x in d.values())
    assert (await client.get("/api/v1/wiki")).json()["wiki_revision"] == 3
    page = (await client.get(f"/api/v1/wiki/documents/{d['readme']['id']}")).json()
    assert page["live_version"]["number"] == 1 and "[design-spec](/wiki/design-spec)" in page["rendered"]
    assert d["design-spec"]["summary"] == "Hybrid retrieval over code and wiki."
    async with deps.sessions() as s:
        assert (await s.execute(select(ChunkRow).where(ChunkRow.corpus == "wiki"))).scalars().first() is not None


async def test_missing_seed_is_actionable_error_and_creates_nothing(client, deps, seeds):
    admin = await login(client, "admin")
    r = await client.post("/api/v1/wiki", json={"seed_paths": [*seeds[:2], "nope/design.md"]}, headers=admin)
    assert r.status_code == 422 and r.json()["details"]["missing"] == ["nope/design.md"]
    async with deps.sessions() as s:
        assert (await s.execute(select(WikiSpace))).first() is None


async def test_edit_creates_draft_that_is_not_live_until_published(client, deps, seeds):  # T-WIKI-02, AC 4/5
    admin = await seeded(client, deps, seeds)
    rid = (await docs(client))["readme"]["id"]
    r = await client.put(f"/api/v1/wiki/documents/{rid}", json={"content": "# Demo Readme\n\nBrand new text about zebras.\n", "base_version": 1}, headers=admin)
    assert r.status_code == 200 and r.json()["number"] == 2 and r.json()["state"] == "draft"
    live = (await client.get(f"/api/v1/wiki/documents/{rid}")).json()
    assert live["live_version"]["number"] == 1 and "zebras" not in live["live_version"]["content"]
    assert live["latest_version"]["number"] == 2
    async with deps.sessions() as s:  # the draft was never chunked or embedded
        assert (await s.execute(select(ChunkRow).where(ChunkRow.text.like("%zebras%")))).first() is None
    pub = await client.post(f"/api/v1/wiki/documents/{rid}/publish/2", headers=admin)
    assert pub.status_code == 202
    assert (await client.get(f"/api/v1/wiki/documents/{rid}")).json()["live_version"]["number"] == 1  # old stays live until indexed
    await run_pending(deps)
    assert (await client.get(f"/api/v1/wiki/documents/{rid}")).json()["live_version"]["number"] == 2
    vs = (await client.get(f"/api/v1/wiki/documents/{rid}/versions")).json()
    assert [v["number"] for v in vs] == [2, 1]
    # restore creates a new draft, never overwrites
    rs = await client.post(f"/api/v1/wiki/documents/{rid}/restore/1", headers=admin)
    assert rs.json()["number"] == 3 and rs.json()["state"] == "draft"
    d = (await client.get(f"/api/v1/wiki/documents/{rid}/diff", params={"a": 1, "b": 2})).json()["diff"]
    assert "+Brand new text about zebras." in d


async def test_edit_conflict_returns_409(client, deps, seeds):
    admin = await seeded(client, deps, seeds)
    rid = (await docs(client))["readme"]["id"]
    ok = await client.put(f"/api/v1/wiki/documents/{rid}", json={"content": "# A\n\nx\n", "base_version": 1}, headers=admin)
    stale = await client.put(f"/api/v1/wiki/documents/{rid}", json={"content": "# B\n\ny\n", "base_version": 1}, headers=admin)
    assert ok.status_code == 200 and stale.status_code == 409 and stale.json()["details"]["latest_version"] == 2


async def test_failed_publish_keeps_previous_version_live(client, deps, seeds):  # T-WIKI-03
    admin = await seeded(client, deps, seeds)
    rid = (await docs(client))["readme"]["id"]
    await client.put(f"/api/v1/wiki/documents/{rid}", json={"content": "# R\n\nnew version two\n", "base_version": 1}, headers=admin)
    deps.embedder.fail = True  # type: ignore[attr-defined]
    await client.post(f"/api/v1/wiki/documents/{rid}/publish/2", headers=admin)
    await run_pending(deps)
    live = (await client.get(f"/api/v1/wiki/documents/{rid}")).json()
    assert live["live_version"]["number"] == 1 and live["live"] is True
    rows = (await client.get("/api/v1/wiki/audit", params={"status": "failed"})).json()
    assert rows and rows[0]["operation"] == "activate_version" and "previous version stays live" in rows[0]["message"]


async def test_archive_hides_page_at_once_and_delete_rules(client, deps, seeds):
    admin = await seeded(client, deps, seeds)
    d = await docs(client)
    rid = d["readme"]["id"]
    rev = (await client.get("/api/v1/wiki")).json()["wiki_revision"]
    assert (await client.post(f"/api/v1/wiki/documents/{rid}/archive", headers=admin)).status_code == 200
    assert (await client.get("/api/v1/wiki")).json()["wiki_revision"] == rev + 1
    assert (await docs(client))["readme"]["live"] is False and (await docs(client))["readme"]["status"] == "archived"
    await client.post("/api/v1/auth/logout", headers=admin)
    await login(client, "user")
    assert "readme" not in await docs(client)  # hidden from users at once, before any vector cleanup
    admin = await login(client, "admin")
    assert (await client.delete(f"/api/v1/wiki/documents/{rid}", headers=admin)).status_code == 200  # archived, unreferenced
    new = await client.post("/api/v1/wiki/documents", json={"slug": "scratch", "title": "Scratch", "content": "# S\n\nx"}, headers=admin)
    assert (await client.delete(f"/api/v1/wiki/documents/{new.json()['id']}", headers=admin)).status_code == 200  # never published
    sid = d["design-spec"]["id"]
    assert (await client.delete(f"/api/v1/wiki/documents/{sid}", headers=admin)).status_code == 409  # published and live: archive instead


async def test_links_backlinks_and_unresolved_targets(client, deps, seeds):  # T-WIKI-07
    await seeded(client, deps, seeds)
    d = await docs(client)
    design = (await client.get(f"/api/v1/wiki/documents/{d['design-spec']['id']}/links")).json()
    by = {x["slug"]: x for x in design["links"]}
    assert by["readme"]["resolved"] is True and by["ghost-page"]["resolved"] is False
    assert [b["slug"] for b in design["backlinks"]] == ["readme"]
    page = (await client.get(f"/api/v1/wiki/documents/{d['design-spec']['id']}")).json()
    assert "ghost-page" in page["rendered"] and "(/wiki/ghost-page)" not in page["rendered"]  # plain text, not a link
    admin = await login(client, "admin")
    await client.post(f"/api/v1/wiki/documents/{d['readme']['id']}/archive", headers=admin)
    design2 = (await client.get(f"/api/v1/wiki/documents/{d['design-spec']['id']}/links")).json()
    assert {x["slug"]: x["resolved"] for x in design2["links"]}["readme"] is False
    idx = (await client.get("/api/v1/wiki/index-page")).json()["markdown"]
    assert "[[design-spec|" in idx and "readme" not in idx


async def test_users_cannot_read_drafts_or_manage(client, deps, seeds):
    admin = await seeded(client, deps, seeds)
    new = await client.post("/api/v1/wiki/documents", json={"slug": "draft-only", "title": "D", "content": "# D\n\nsecret plan"}, headers=admin)
    await client.post("/api/v1/auth/logout", headers=admin)
    user = await login(client, "user")
    assert "draft-only" not in await docs(client)
    assert (await client.get(f"/api/v1/wiki/documents/{new.json()['id']}")).status_code == 404
    assert (await client.put(f"/api/v1/wiki/documents/{new.json()['id']}", json={"content": "x"}, headers=user)).status_code == 403
    assert (await client.get("/api/v1/wiki/audit")).status_code == 403


async def test_save_and_publish_warn_with_line_numbers_not_values(client, deps, seeds):
    admin = await seeded(client, deps, seeds)
    new = await client.post("/api/v1/wiki/documents", json={"slug": "ops", "title": "Ops", "content": f"# Ops\n\nkey = {FAKE_AWS}\n"}, headers=admin)
    assert new.json()["warnings"]["secrets"] == [{"rule": "aws_access_key", "line": 3}] and FAKE_AWS not in new.text
    pub = await client.post(f"/api/v1/wiki/documents/{new.json()['id']}/publish/1", headers=admin)
    assert pub.json()["warnings"]["secrets"][0]["line"] == 3
    await run_pending(deps)
    async with deps.sessions() as s:
        chunks = " ".join(r.text for r in (await s.execute(select(ChunkRow).where(ChunkRow.path == "ops"))).scalars())
    assert FAKE_AWS not in chunks  # indexed text is redacted


async def test_wiki_audit_reads_top_to_bottom(client, deps, seeds):  # T-WIKI-09, AC 14
    await seeded(client, deps, seeds)
    rows = (await client.get("/api/v1/wiki/audit")).json()
    ops = [r["operation"] for r in rows]
    assert ops[:4] == ["create_wiki", "seed", "publish", "seed"]
    one = [r for r in rows if r["document_id"] == (await docs(client))["readme"]["id"]]
    assert [r["operation"] for r in one] == ["seed", "publish", "chunk", "scan", "embed", "upsert", "links", "activate_version"]
    assert one[2]["process"] == "worker" and one[0]["process"] == "api" and "Split `readme` into" in one[2]["message"]
    assert one[-1]["message"] == "`readme` version 1 is now searchable"
    filtered = (await client.get("/api/v1/wiki/audit", params={"operation": "activate_version"})).json()
    assert len(filtered) == 3 and all(r["job_id"] for r in filtered)
    assert (await client.get("/api/v1/wiki/audit", params={"job_id": filtered[0]["job_id"]})).json()[0]["job_id"] == filtered[0]["job_id"]


async def test_audit_is_exactly_one_row_per_change_and_append_only(client, deps, seeds):
    admin = await seeded(client, deps, seeds)
    rid = (await docs(client))["readme"]["id"]
    async def n(op): 
        async with deps.sessions() as s:
            return len((await s.execute(select(WikiAudit).where(WikiAudit.operation == op))).scalars().all())
    e0, a0, r0 = await n("edit"), await n("archive"), await n("restore")
    await client.put(f"/api/v1/wiki/documents/{rid}", json={"content": "# R\n\nx"}, headers=admin)
    await client.post(f"/api/v1/wiki/documents/{rid}/restore/1", headers=admin)
    await client.post(f"/api/v1/wiki/documents/{rid}/archive", headers=admin)
    assert (await n("edit"), await n("archive"), await n("restore")) == (e0 + 1, a0 + 1, r0 + 1)
    async with deps.sessions() as s:
        with pytest.raises(Exception, match="append-only"):
            await s.execute(text("update wiki_audit set message = 'tampered'"))
        await s.rollback()
        all_details = json.dumps([a.details for a in (await s.execute(select(WikiAudit))).scalars()])
    assert "Brand new" not in all_details and "Hybrid retrieval over code" not in all_details  # no page text in details


async def test_state_change_and_its_audit_row_commit_together(deps, seeds):
    from app.wiki import service as svc
    async with deps.sessions() as s:
        sp = await svc.create_wiki(deps, s, "W", seeds, "admin")
        doc = (await s.execute(select(WikiDocument).where(WikiDocument.slug == "readme"))).scalar_one()
        doc_id, sp_id = doc.id, sp.id
        await svc.archive(deps, s, doc_id, "admin")
        await s.rollback()  # the archive and its audit row roll back as one
        refreshed = await s.get(WikiDocument, doc_id)
        assert refreshed.status == "active"
        assert (await s.execute(select(WikiAudit).where(WikiAudit.operation == "archive"))).first() is None
    assert sp_id
