"""Job records (JOB-001..005): PostgreSQL row first, then enqueue. Idempotent by key."""
from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select

from app.container import Deps
from app.db.models import BackgroundJob
from app.observability import ids

log = logging.getLogger("app.jobs")
QUEUE_FOR_KIND = {"ingestion": "ingest", "ingestion_preview": "ingest", "wiki_index": "index", "wiki_build": "wiki",
                  "wiki_write": "wiki", "wiki_lint": "wiki", "wiki_refresh": "wiki", "evaluation": "evaluate", "user_evaluation": "evaluate",
                  "comparison": "evaluate", "cleanup": "ingest", "rebuild": "index"}


async def submit_job(deps: Deps, kind: str, payload: dict[str, Any], *, created_by: str = "", idempotency_key: str | None = None,
                     max_attempts: int = 3) -> tuple[str, bool]:
    """Record a job and enqueue it. Returns (job_id, created). A queue outage leaves the row ``queued`` for the reconciler."""
    async with deps.sessions() as s:
        if idempotency_key:
            existing = (await s.execute(select(BackgroundJob).where(BackgroundJob.idempotency_key == idempotency_key))).scalar_one_or_none()
            if existing is not None:
                return existing.id, False
        job = BackgroundJob(kind=kind, queue=QUEUE_FOR_KIND.get(kind, "default"), status="queued", payload=payload,
                            idempotency_key=idempotency_key, max_attempts=max_attempts, created_by=created_by,
                            trace_context=ids.traceparent())
        s.add(job)
        await s.commit()
        job_id, queue = job.id, job.queue
    try:
        await deps.queue.enqueue(queue, job_id, {"kind": kind, "traceparent": ids.traceparent()})
    except Exception as exc:  # noqa: BLE001 - recorded; reconciler re-enqueues when the queue is back
        log.warning("enqueue failed; job stays queued for reconciliation", extra={"x_job": job_id, "x_error": repr(exc)})
    return job_id, True
