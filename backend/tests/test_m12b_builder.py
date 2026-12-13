"""M1.2b: Wiki builder (T-WIKI-04..06, CE tests 17 and 21)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from sqlalchemy import select

from app.context.promptstore import PROMPTS, load_prompt
from app.db.models import (
    ChunkRow,
    GoldenDataset,
    GoldenDatasetItem,
    GoldenDatasetVersion,
    WikiDocument,
    WikiDocumentVersion,
)
from app.jobs.worker import run_pending
from app.wiki import builder
from tests.conftest import login
from tests.fixtures import make_repo
from tests.test_m12_wiki import seeded, seeds  # noqa: F401  (fixtures)


@pytest.fixture
async def world(client, deps, seeds, tmp_path):  # noqa: F811
    admin = await seeded(client, deps, seeds)
    root = make_repo(tmp_path / "repo")
    r = await client.post("/api/v1/repositories", json={"name": "demo", "root_path": str(root)}, headers=admin)
    rid = r.json()["id"]
    await client.post("/api/v1/ingestion/jobs", json={"repository_id": rid}, headers=admin)
    await run_pending(deps)
    return admin, rid


async def build(client, deps, admin, rid, approve=True):
    b = (await client.post("/api/v1/wiki/build", json={"repository_id": rid}, headers=admin)).json()
    if approve:
        await client.post(f"/api/v1/wiki/build/{b['id']}/approve-plan", headers=admin)
        await run_pending(deps)
        b = (await client.get(f"/api/v1/wiki/build/{b['id']}")).json()
    return b


async def test_plan_shows_pages_and_cost_and_needs_active_index(client, deps, world, seeds):
    admin, rid = world
    b = await build(client, deps, admin, rid, approve=False)
    assert b["status"] == "planned" and 2 <= len(b["plan"]) <= 25 and b["estimate"]["usd"] >= 0 and b["estimate"]["pages"] == len(b["plan"])
    assert "project-overview" in {p["slug"] for p in b["plan"]}
    async with deps.sessions() as s:  # nothing written before approval
        assert (await s.execute(select(WikiDocumentVersion).where(WikiDocumentVersion.build_id == b["id"]))).first() is None
    empty = (await client.post("/api/v1/repositories", json={"name": "e", "root_path": str(Path(seeds[0]).parent)}, headers=admin)).json()["id"]
    assert (await client.post("/api/v1/wiki/build", json={"repository_id": empty}, headers=admin)).status_code == 422


async def test_page_cap_is_honoured(client, deps, world):  # T-WIKI-04
    admin, rid = world
    deps.config.wiki_max_pages = 2
    b = await build(client, deps, admin, rid, approve=False)
    assert len(b["plan"]) == 2


async def test_admin_can_edit_plan_before_spend(client, deps, world):
    admin, rid = world
    b = await build(client, deps, admin, rid, approve=False)
    keep = [p for p in b["plan"] if p["slug"] == "project-overview"]
    keep.append({"slug": "extra-page", "title": "Extra", "type": "concept", "purpose": "added by admin", "sources": ["README.md"], "links": []})
    edited = (await client.put(f"/api/v1/wiki/build/{b['id']}/plan", json={"plan": keep}, headers=admin)).json()
    assert [p["slug"] for p in edited["plan"]] == ["project-overview", "extra-page"]
    await client.post(f"/api/v1/wiki/build/{b['id']}/approve-plan", headers=admin)
    assert (await client.put(f"/api/v1/wiki/build/{b['id']}/plan", json={"plan": keep}, headers=admin)).status_code == 409


async def test_one_failed_page_does_not_stop_the_rest(client, deps, world):  # T-WIKI-04
    admin, rid = world
    deps.chat.fail_slugs = {"src"}  # type: ignore[attr-defined]
    b = await build(client, deps, admin, rid)
    pages = b["results"]["pages"]
    assert pages["src"]["status"] == "failed" and pages["project-overview"]["status"] == "draft" and len(b["drafts"]) == len(b["plan"]) - 1
    async with deps.sessions() as s:
        from app.db.models import BackgroundJob
        assert (await s.execute(select(BackgroundJob).where(BackgroundJob.kind == "wiki_write"))).scalar_one().status == "partially_succeeded"


async def test_no_generated_page_is_searchable_before_approval(client, deps, world):  # T-WIKI-05
    admin, rid = world
    b = await build(client, deps, admin, rid)
    assert b["status"] == "review" and b["drafts"] and all(d["state"] == "draft" for d in b["drafts"])
    async with deps.sessions() as s:
        gen = (await s.execute(select(WikiDocument).where(WikiDocument.origin == "generated"))).scalars().all()
        assert gen and all(d.indexed_version_id is None for d in gen)
        draft_ids = [d["version_id"] for d in b["drafts"]]
        assert (await s.execute(select(ChunkRow).where(ChunkRow.wiki_version_id.in_(draft_ids)))).first() is None
    docs = {d["slug"] for d in (await client.get("/api/v1/wiki/documents")).json() if d["live"]}
    assert "project-overview" not in docs
    # approve one: only that page becomes live after indexing
    one = b["drafts"][0]
    await client.post("/api/v1/wiki/drafts/approve", json={"version_ids": [one["version_id"]]}, headers=admin)
    await run_pending(deps)
    live = {d["slug"] for d in (await client.get("/api/v1/wiki/documents")).json() if d["live"]}
    assert one["slug"] in live and len(live - {"readme", "requirements-spec", "design-spec"}) == 1
    # approve all remaining
    await client.post("/api/v1/wiki/drafts/approve", json={"build_id": b["id"]}, headers=admin)
    await run_pending(deps)
    live = {d["slug"] for d in (await client.get("/api/v1/wiki/documents")).json() if d["live"]}
    assert {d["slug"] for d in b["drafts"]} <= live
    ops = [r["operation"] for r in (await client.get("/api/v1/wiki/audit", params={"build_id": b["id"]})).json()]
    assert {"plan", "approve_plan", "write_page", "verify", "approve"} <= set(ops)


async def test_reject_keeps_draft_out_of_search(client, deps, world):
    admin, rid = world
    b = await build(client, deps, admin, rid)
    vid = b["drafts"][0]["version_id"]
    assert (await client.post("/api/v1/wiki/drafts/reject", json={"version_ids": [vid]}, headers=admin)).json() == {"rejected": 1}
    assert (await client.post("/api/v1/wiki/drafts/approve", json={"version_ids": [vid]}, headers=admin)).status_code == 404


async def test_generated_pages_verify_cleanly_and_carry_sources(client, deps, world):
    admin, rid = world
    b = await build(client, deps, admin, rid)
    d = b["drafts"][0]
    assert d["verification"]["ok"] is True, d["verification"]
    assert d["sources"] and d["provenance"]["rulebook_version"] == "1" and d["provenance"]["generated"] is True


def src(path="a.py", lines=10):
    return [{"path": path, "lines": lines}]


FULL = "# T\n\n## Summary\nS.\n\n## How it works\nSee a.py#L1-L5.\n\n## Where it lives\na.py#L2-L3\n\n## Related pages\n[[other]]\n\n## Open questions\nNone.\n"


def test_verification_flags_each_problem():  # T-WIKI-06
    ok = builder.verify_page(FULL, src(), {"other"}, set(), False)
    assert ok["ok"] is True
    assert any("not supplied" in p for p in builder.verify_page(FULL.replace("a.py#L2-L3", "ghost.py#L2-L3"), src(), {"other"}, set(), False)["problems"])
    assert any("do not exist" in p for p in builder.verify_page(FULL.replace("L2-L3", "L2-L99"), src(), {"other"}, set(), False)["problems"])
    assert any("unknown page" in p for p in builder.verify_page(FULL, src(), set(), set(), False)["problems"])
    assert any("missing section" in p for p in builder.verify_page(FULL.replace("## Open questions", "## Misc"), src(), {"other"}, set(), False)["problems"])
    assert any("secret" in p for p in builder.verify_page(FULL + "\nkey AKIAABCDEFGHIJKLMNOP\n", src(), {"other"}, set(), False)["problems"])
    assert any("golden" in p for p in builder.verify_page(FULL, src(), {"other"}, set(), True)["problems"])
    assert any("no citations" in p for p in builder.verify_page("# T\n\n## Summary\nS.\n", src(), set(), set(), False)["problems"])


async def test_golden_answer_in_generated_page_is_flagged(client, deps, world):
    admin, rid = world
    async with deps.sessions() as s:
        ds = GoldenDataset(name="g")
        s.add(ds)
        await s.flush()
        v = GoldenDatasetVersion(dataset_id=ds.id, number=1)
        s.add(v)
        await s.flush()
        s.add(GoldenDatasetItem(version_id=v.id, record_id="r", question="q", reference_answer="This area is implemented in src/auth.py"))
        await s.commit()
    b = await build(client, deps, admin, rid)
    flagged = [d for d in b["drafts"] if "contains a golden reference answer" in d["verification"]["problems"]]
    assert flagged


async def test_source_budget_is_respected_and_recorded(client, deps, world):  # CE-17
    admin, rid = world
    deps.config.wiki_source_tokens = 40
    b = await build(client, deps, admin, rid)
    for r in deps.chat.calls("write_page"):  # type: ignore[attr-defined]
        assert sum(s["tokens"] for s in r.meta["sources"]) <= 40
    assert any(s["truncated"] for d in b["drafts"] for s in d["provenance"]["sources"])


async def test_rulebook_in_every_request(client, deps, world):  # CE-21
    admin, rid = world
    b = await build(client, deps, admin, rid)
    reqs = deps.chat.calls("plan") + deps.chat.calls("write_page")  # type: ignore[attr-defined]
    rb = load_prompt("wiki-rulebook").body
    assert len(reqs) >= 3 and all(rb in r.system for r in reqs)
    assert all(d["provenance"]["rulebook_version"] == "1" for d in b["drafts"]) and b["rulebook_version"] == "1"


def test_prompt_files_are_versioned_and_unchanged_without_a_bump():
    recorded = json.loads((PROMPTS / "VERSIONS.json").read_text(encoding="utf-8"))
    for f in PROMPTS.glob("*.md"):
        raw = f.read_text(encoding="utf-8")
        p = load_prompt(f.stem)
        rec = recorded[f.stem]
        assert p.purpose and "change_reason" in raw and "evaluation_run" in raw
        if hashlib.sha256(raw.encode()).hexdigest() != rec["sha256"]:
            assert p.version > rec["version"], f"{f.name} was edited without bumping its version (then run scripts/update_prompt_versions.py)"


async def test_user_cannot_build(client, deps, world):
    admin, rid = world
    await client.post("/api/v1/auth/logout", headers=admin)
    user = await login(client, "user")
    assert (await client.post("/api/v1/wiki/build", json={"repository_id": rid}, headers=user)).status_code == 403
