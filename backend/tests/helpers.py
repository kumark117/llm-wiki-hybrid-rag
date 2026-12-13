"""Shared test helpers: build a world (indexed repo + seeded and generated Wiki) with fakes."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from app.jobs.worker import run_pending
from tests.conftest import login
from tests.fixtures import make_repo


async def make_world(client, deps, seeds: list[str], tmp_path: Path, *, approve_generated: bool = True) -> dict[str, Any]:
    """Seed the Wiki, ingest the fixture repo, build and (optionally) approve all generated pages."""
    admin = await login(client, "admin")
    await client.post("/api/v1/wiki", json={"name": "W", "seed_paths": seeds}, headers=admin)
    await run_pending(deps)
    root = make_repo(tmp_path / "repo")
    rid = (await client.post("/api/v1/repositories", json={"name": "demo", "root_path": str(root)}, headers=admin)).json()["id"]
    await client.post("/api/v1/ingestion/jobs", json={"repository_id": rid}, headers=admin)
    await run_pending(deps)
    b = (await client.post("/api/v1/wiki/build", json={"repository_id": rid}, headers=admin)).json()
    await client.post(f"/api/v1/wiki/build/{b['id']}/approve-plan", headers=admin)
    await run_pending(deps)
    if approve_generated:
        await client.post("/api/v1/wiki/drafts/approve", json={"build_id": b["id"]}, headers=admin)
        await run_pending(deps)
    return {"admin": admin, "repo_id": rid, "root": root, "build_id": b["id"]}


async def ask(client, question: str, headers: dict[str, str], mode: str | None = None) -> dict[str, Any]:
    r = await client.post("/api/v1/query", json={"question": question, **({"retrieval_mode": mode} if mode else {})}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


async def manifest(client, run_id: str) -> dict[str, Any]:
    return (await client.get(f"/api/v1/query/{run_id}/context")).json()
