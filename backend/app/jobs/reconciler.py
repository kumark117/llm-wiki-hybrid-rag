"""Restart safety (JOB-006): re-enqueue lost queued jobs and recover running jobs whose heartbeat expired."""
from __future__ import annotations

import datetime as dt
import logging

from sqlalchemy import select

from app.container import Deps
from app.db.base import utcnow
from app.db.models import BackgroundJob

log = logging.getLogger("app.jobs")


async def reconcile(deps: Deps) -> dict[str, int]:
    """One pass. Rows are claimed with FOR UPDATE SKIP LOCKED on PostgreSQL so two processes never take the same job (ignored on SQLite)."""
    out = {"requeued": 0, "recovered": 0, "failed": 0}
    cutoff = utcnow() - dt.timedelta(seconds=deps.config.heartbeat_timeout_seconds)
    to_enqueue: list[tuple[str, str, str]] = []
    async with deps.sessions() as s:
        stale = (await s.execute(select(BackgroundJob).where(BackgroundJob.status == "running", BackgroundJob.heartbeat_at < cutoff)
                                 .with_for_update(skip_locked=True))).scalars().all()
        for j in stale:
            if j.attempts < j.max_attempts:
                j.status, out["recovered"] = "queued", out["recovered"] + 1
            else:
                j.status, j.error, j.finished_at, out["failed"] = "failed", "worker lost (heartbeat expired)", utcnow(), out["failed"] + 1
        await s.flush()
        try:
            in_queue = await deps.queue.pending_ids()
        except Exception:  # noqa: BLE001 - broker down: try again next pass
            in_queue = None
        if in_queue is not None:
            queued = (await s.execute(select(BackgroundJob).where(BackgroundJob.status == "queued").with_for_update(skip_locked=True))).scalars().all()
            to_enqueue = [(j.queue, j.id, j.kind) for j in queued if j.id not in in_queue]
        await s.commit()
    for queue, jid, kind in to_enqueue:
        try:
            await deps.queue.enqueue(queue, jid, {"kind": kind})
            out["requeued"] += 1
        except Exception:  # noqa: BLE001
            log.warning("re-enqueue failed", extra={"x_job": jid})
    return out


async def cancel_job(deps: Deps, job_id: str) -> str:
    """Queued jobs are cancelled at once; running jobs stop at their next safe checkpoint."""
    async with deps.sessions() as s:
        j = await s.get(BackgroundJob, job_id)
        if j is None:
            return "missing"
        if j.status == "queued":
            j.status, j.finished_at = "cancelled", utcnow()
        elif j.status == "running":
            j.cancel_requested = True
        await s.commit()
        return j.status


async def retry_job(deps: Deps, job_id: str) -> str:
    """Manual retry of a failed or cancelled job (attempts restart; automatic retries stay bounded)."""
    async with deps.sessions() as s:
        j = await s.get(BackgroundJob, job_id)
        if j is None or j.status not in ("failed", "cancelled"):
            return j.status if j else "missing"
        j.status, j.attempts, j.error, j.cancel_requested, j.finished_at = "queued", 0, "", False, None
        queue = j.queue
        await s.commit()
    await deps.queue.enqueue(queue, job_id, {})
    return "queued"
