"""Repositories and ingestion jobs (ING-001, ING-005, ING-006, JOB-003)."""
from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Header, Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.deps import AdminUser, Db, DepsDep
from app.db.models import BackgroundJob, IndexVersion, Repository
from app.domain.errors import NotFound
from app.ingestion.scanner import check_root_allowed
from app.jobs.service import submit_job

router = APIRouter(tags=["ingestion"])


class RepoIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    root_path: str
    profile: dict[str, Any] = Field(default_factory=dict)


class RepoRef(BaseModel):
    repository_id: str


@router.post("/repositories", status_code=201)
async def create_repository(body: RepoIn, s: Db, deps: DepsDep, _: AdminUser) -> dict[str, str]:
    """Register a repository. The root must exist and be inside REPOSITORY_ROOT (when set)."""
    check_root_allowed(body.root_path, deps.settings.repository_root)
    r = Repository(name=body.name, root_path=body.root_path, profile=body.profile)
    s.add(r)
    await s.flush()
    return {"id": r.id, "name": r.name}


@router.get("/repositories")
async def list_repositories(s: Db, _: AdminUser) -> list[dict[str, Any]]:
    """Repositories with their active index version."""
    out = []
    for r in (await s.execute(select(Repository))).scalars():
        iv = await s.get(IndexVersion, r.active_index_version_id) if r.active_index_version_id else None
        out.append({"id": r.id, "name": r.name, "root_path": r.root_path, "profile": r.profile,
                    "active_index": {"id": iv.id, "number": iv.number, "namespace": iv.namespace, "counts": iv.counts} if iv else None})
    return out


@router.get("/repositories/{repo_id}/versions")
async def index_versions(repo_id: str, s: Db, _: AdminUser) -> list[dict[str, Any]]:
    """Index version history (rollback targets)."""
    rows = (await s.execute(select(IndexVersion).where(IndexVersion.repository_id == repo_id).order_by(IndexVersion.number.desc()))).scalars()
    return [{"id": v.id, "number": v.number, "namespace": v.namespace, "status": v.status, "counts": v.counts,
             "created_at": v.created_at.isoformat()} for v in rows]


@router.post("/ingestion/jobs", status_code=202)
async def start_ingestion(body: RepoRef, response: Response, s: Db, deps: DepsDep, user: AdminUser,
                          idempotency_key: Annotated[str | None, Header()] = None) -> dict[str, Any]:
    """Queue an ingestion run. The same Idempotency-Key returns the same job."""
    if await s.get(Repository, body.repository_id) is None:
        raise NotFound("Repository not found")
    await s.commit()
    jid, created = await submit_job(deps, "ingestion", {"repository_id": body.repository_id, "dry_run": False},
                                    created_by=user.id, idempotency_key=idempotency_key)
    return {"job_id": jid, "status": "queued", "created": created}


@router.post("/ingestion/preview", status_code=202)
async def preview_ingestion(body: RepoRef, s: Db, deps: DepsDep, user: AdminUser) -> dict[str, Any]:
    """Dry run: lists files and chunks added/changed/removed/skipped without provider or index writes."""
    if await s.get(Repository, body.repository_id) is None:
        raise NotFound("Repository not found")
    await s.commit()
    jid, _ = await submit_job(deps, "ingestion_preview", {"repository_id": body.repository_id}, created_by=user.id)
    return {"job_id": jid, "status": "queued"}


@router.get("/ingestion/jobs")
async def list_ingestion_jobs(s: Db, _: AdminUser, limit: int = 50, offset: int = 0) -> list[dict[str, Any]]:
    """Ingestion job history, newest first."""
    q = select(BackgroundJob).where(BackgroundJob.kind.in_(["ingestion", "ingestion_preview"])).order_by(BackgroundJob.created_at.desc())
    return [{"id": j.id, "kind": j.kind, "status": j.status, "progress": j.progress, "result": j.result, "error": j.error,
             "created_at": j.created_at.isoformat()} for j in (await s.execute(q.limit(min(limit, 200)).offset(offset))).scalars()]
