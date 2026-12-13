"""Run one job: status transitions, heartbeat, progress events, bounded retries, cancellation."""
from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select

from app.container import Deps
from app.db.base import utcnow
from app.db.models import BackgroundJob, IngestionJobEvent
from app.domain.errors import ProviderError
from app.jobs.registry import HANDLERS
from app.observability import ids

log = logging.getLogger("app.jobs")


class JobCancelled(Exception):
    """Raised at a safe checkpoint when cancellation was requested."""


class JobContext:
    """Handed to handlers: progress reporting, heartbeat and cancellation checks."""

    def __init__(self, deps: Deps, job_id: str) -> None:
        self.deps, self.job_id = deps, job_id

    async def progress(self, fraction: float, stage: str, message: str, **details: Any) -> None:
        """Record progress, refresh the heartbeat and publish a live event."""
        async with self.deps.sessions() as s:
            job = await s.get(BackgroundJob, self.job_id)
            if job is not None:
                job.progress = max(0.0, min(1.0, fraction))
                job.heartbeat_at = utcnow()
            s.add(IngestionJobEvent(job_id=self.job_id, stage=stage, message=message, details=self.deps.redactor.data(details)))
            await s.commit()
        self.deps.events.publish(f"job:{self.job_id}", {"job_id": self.job_id, "stage": stage, "message": message, "progress": fraction})

    async def check_cancel(self) -> None:
        """Raise JobCancelled if an admin asked to cancel (checked between batches)."""
        async with self.deps.sessions() as s:
            job = await s.get(BackgroundJob, self.job_id)
            if job is not None and job.cancel_requested:
                raise JobCancelled()


async def run_job(deps: Deps, job_id: str) -> str:
    """Execute a queued job and return its final status."""
    async with deps.sessions() as s:
        job = await s.get(BackgroundJob, job_id)
        if job is None or job.status != "queued":
            return job.status if job else "missing"
        job.status, job.attempts, job.heartbeat_at = "running", job.attempts + 1, utcnow()
        kind, payload, attempts, max_attempts, tp = job.kind, dict(job.payload), job.attempts, job.max_attempts, job.trace_context
        await s.commit()
    parsed = ids.parse_traceparent(tp)
    fn = HANDLERS.get(kind)
    status, result, error = "failed", {}, ""
    with ids.bind(job_id=job_id, trace_id=parsed[0] if parsed else ids.new_trace_id()):
        try:
            if fn is None:
                raise RuntimeError(f"no handler registered for job kind {kind!r}")
            async with deps.tracer.span(f"job:{kind}", "jobs", job_id=job_id, attempt=attempts):
                result = await fn(deps, JobContext(deps, job_id), payload)
            status = result.pop("status", "succeeded")
        except JobCancelled:
            status = "cancelled"
        except ProviderError as exc:
            error = deps.redactor.text(exc.message)
            status = "queued" if exc.transient and attempts < max_attempts else "failed"
        except Exception as exc:  # noqa: BLE001 - recorded as a structured failure
            error = deps.redactor.text(f"{type(exc).__name__}: {exc}")
            log.error("job failed", exc_info=exc)
    async with deps.sessions() as s:
        job = await s.get(BackgroundJob, job_id)
        assert job is not None
        job.status, job.error = status, error
        if status != "queued":
            job.finished_at, job.result = utcnow(), result
            job.progress = 1.0 if status in ("succeeded", "partially_succeeded") else job.progress
        await s.commit()
    if status == "queued":  # transient failure: retry (bounded by max_attempts)
        await deps.queue.enqueue(job.queue, job_id, {"kind": kind})
    deps.events.publish(f"job:{job_id}", {"job_id": job_id, "stage": "done", "status": status})
    return status


async def pending_jobs(deps: Deps) -> list[str]:
    """Ids of jobs currently ``queued`` in PostgreSQL."""
    async with deps.sessions() as s:
        return list((await s.execute(select(BackgroundJob.id).where(BackgroundJob.status == "queued"))).scalars())
