"""Job status, events and (M2.1) control."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from sqlalchemy import select

from app.api.deps import AdminUser, AnyUser, Db, DepsDep
from app.db.models import BackgroundJob, IngestionJobEvent
from app.domain.errors import Forbidden, NotFound
from app.jobs.reconciler import cancel_job, retry_job

router = APIRouter(tags=["jobs"])


def _view(j: BackgroundJob) -> dict[str, Any]:
    return {"id": j.id, "kind": j.kind, "queue": j.queue, "status": j.status, "progress": j.progress, "attempts": j.attempts,
            "max_attempts": j.max_attempts, "result": j.result, "error": j.error, "cancel_requested": j.cancel_requested,
            "created_at": j.created_at.isoformat(), "finished_at": j.finished_at.isoformat() if j.finished_at else None}


@router.get("/jobs/{job_id}")
async def get_job(job_id: str, s: Db, user: AnyUser) -> dict[str, Any]:
    """Job status and details. Users may read only jobs they created."""
    j = await s.get(BackgroundJob, job_id)
    if j is None:
        raise NotFound("Job not found")
    if user.role != "admin" and j.created_by != user.id:
        raise Forbidden("Not your job")
    return _view(j)


@router.get("/jobs")
async def list_jobs(s: Db, _: AdminUser, status: str | None = None, limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
    """All jobs, newest first, optionally filtered by status."""
    q = select(BackgroundJob).order_by(BackgroundJob.created_at.desc())
    if status:
        q = q.where(BackgroundJob.status == status)
    return [_view(j) for j in (await s.execute(q.limit(min(limit, 200)).offset(offset))).scalars()]


@router.get("/jobs/{job_id}/events")
async def job_events(job_id: str, s: Db, user: AnyUser) -> list[dict[str, Any]]:
    """Progress events for a job, in order."""
    j = await s.get(BackgroundJob, job_id)
    if j is None:
        raise NotFound("Job not found")
    if user.role != "admin" and j.created_by != user.id:
        raise Forbidden("Not your job")
    rows = (await s.execute(select(IngestionJobEvent).where(IngestionJobEvent.job_id == job_id).order_by(IngestionJobEvent.id))).scalars()
    return [{"ts": e.ts.isoformat(), "stage": e.stage, "message": e.message, "details": e.details} for e in rows]


@router.post("/jobs/{job_id}/cancel")
async def cancel(job_id: str, deps: DepsDep, s: Db, _: AdminUser) -> dict[str, str]:
    """Cancel a queued job now, or ask a running one to stop at its next safe checkpoint."""
    if await s.get(BackgroundJob, job_id) is None:
        raise NotFound("Job not found")
    await s.commit()
    return {"status": await cancel_job(deps, job_id)}


@router.post("/jobs/{job_id}/retry")
async def retry(job_id: str, deps: DepsDep, s: Db, _: AdminUser) -> dict[str, str]:
    """Re-queue a failed or cancelled job."""
    if await s.get(BackgroundJob, job_id) is None:
        raise NotFound("Job not found")
    await s.commit()
    return {"status": await retry_job(deps, job_id)}
