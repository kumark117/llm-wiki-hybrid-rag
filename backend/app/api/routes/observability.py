"""Logs & Traces API (OBS-005, OBS-006, OBS-009). Admins see raw logs; users see only the stages of their own runs."""
from __future__ import annotations

import asyncio
import datetime as dt
import json
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import func, select

from app.api.deps import AdminUser, AnyUser, Db, DepsDep
from app.db.models import (
    BackgroundJob,
    ContextManifestRow,
    EvaluationRun,
    IndexVersion,
    LogEvent,
    QueryRun,
    SpanRow,
    WikiDocument,
    WikiSpace,
)
from app.domain.errors import Forbidden, NotFound
from app.observability import sink

router = APIRouter(tags=["observability"])
DEBUG_MAX_MINUTES = 60


class DebugIn(BaseModel):
    minutes: int = 0  # 0 switches capture off


def _log_view(x: LogEvent) -> dict[str, Any]:
    return {"id": x.id, "ts": x.ts.isoformat(), "severity": x.severity, "component": x.component, "message": x.message, "request_id": x.request_id,
            "run_id": x.run_id, "job_id": x.job_id, "trace_id": x.trace_id, "data": x.data}


@router.get("/observability/logs")
async def logs(deps: DepsDep, s: Db, _: AdminUser, severity: str | None = None, component: str | None = None, request_id: str | None = None,
               run_id: str | None = None, job_id: str | None = None, trace_id: str | None = None, since_minutes: int | None = None, q: str | None = None,
               limit: int = 200, offset: int = 0) -> list[dict[str, Any]]:
    """Search structured logs (filter by time, severity, component and any correlation id)."""
    await sink.flush(deps)
    query = select(LogEvent).order_by(LogEvent.id.desc())
    for col, val in ((LogEvent.severity, severity), (LogEvent.request_id, request_id), (LogEvent.run_id, run_id), (LogEvent.job_id, job_id), (LogEvent.trace_id, trace_id)):
        if val:
            query = query.where(col == val)
    if component:
        query = query.where(LogEvent.component.like(f"{component}%"))
    if q:
        query = query.where(LogEvent.message.ilike(f"%{q}%"))
    if since_minutes:
        query = query.where(LogEvent.ts >= dt.datetime.now(dt.UTC) - dt.timedelta(minutes=since_minutes))
    return [_log_view(x) for x in (await s.execute(query.limit(min(limit, 1000)).offset(offset))).scalars()]


@router.get("/observability/traces/{trace_id}")
async def trace(trace_id: str, deps: DepsDep, s: Db, user: AnyUser) -> dict[str, Any]:
    """Trace waterfall. Users may open traces of their own runs, with stage names and timings only."""
    await sink.flush(deps)
    spans = list((await s.execute(select(SpanRow).where(SpanRow.trace_id == trace_id))).scalars())
    if not spans:
        raise NotFound("Trace not found")
    if user.role != "admin":
        own = (await s.execute(select(QueryRun.id).where(QueryRun.trace_id == trace_id, QueryRun.user_id == user.id))).first()
        if own is None:
            raise Forbidden("Not your trace")
        for sp in spans:
            sp.attributes = {}
    tree = sink.build_tree(spans)
    return {"trace_id": trace_id, "spans": len(spans), "total_ms": max((t["duration_ms"] for t in tree), default=0), "tree": tree}


@router.get("/observability/runs/{run_id}")
async def run_view(run_id: str, deps: DepsDep, s: Db, user: AnyUser) -> dict[str, Any]:
    """Query/run detail: the run, its trace and related logs (OBS-006). Users see stages and the context summary only."""
    await sink.flush(deps)
    run = await s.get(QueryRun, run_id)
    if run is None:
        raise NotFound("Run not found")
    if run.user_id != user.id and user.role != "admin":
        raise Forbidden("Not your run")
    spans = list((await s.execute(select(SpanRow).where(SpanRow.run_id == run_id))).scalars())
    m = await s.get(ContextManifestRow, run_id)
    out: dict[str, Any] = {"run_id": run_id, "trace_id": run.trace_id, "request_id": run.request_id, "status": run.status, "timings": run.timings,
                           "stages": [{"name": sp.name, "ms": sp.duration_ms, "status": sp.status} for sp in sorted(spans, key=lambda x: x.started_at)],
                           "context_summary": ({"evidence_used": m.manifest["budget"]["evidence_used"], "evidence_limit": m.manifest["budget"]["evidence_limit"],
                                                "candidates": len(m.manifest["candidates"])} if m else None)}
    if user.role == "admin":
        out["logs"] = [_log_view(x) for x in (await s.execute(select(LogEvent).where(LogEvent.run_id == run_id).order_by(LogEvent.id))).scalars()]
        out["spans"] = sink.build_tree(spans)
    return out


@router.get("/observability/metrics")
async def metrics(deps: DepsDep, _: AdminUser, hours: int = 24) -> dict[str, Any]:
    """Health cards: p50/p95 latency, tokens and cost, cache hit rate, job failures, evaluation trend."""
    await sink.flush(deps)
    return await sink.metrics(deps, hours)


@router.get("/observability/events")
async def live_tail(deps: DepsDep, _: AdminUser) -> StreamingResponse:
    """Live log tail over Server-Sent Events (keepalive every 15 s; disable proxy buffering)."""
    async def gen() -> AsyncIterator[str]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=500)

        def push(rec: dict[str, Any]) -> None:
            try:
                q.put_nowait(rec)
            except asyncio.QueueFull:
                pass

        deps.log_buffer.listeners.append(push)
        try:
            yield ": connected\n\n"
            while True:
                try:
                    rec = await asyncio.wait_for(q.get(), 15)
                    yield f"event: log\ndata: {json.dumps(rec, default=str)}\n\n"
                except TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            if push in deps.log_buffer.listeners:
                deps.log_buffer.listeners.remove(push)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/observability/debug")
async def debug_capture(body: DebugIn, deps: DepsDep, user: AdminUser) -> dict[str, Any]:
    """Local debug flag: capture question/answer text in spans for a limited time. A banner shows while it is on."""
    minutes = max(0, min(body.minutes, DEBUG_MAX_MINUTES))
    deps.tracer.capture_until = dt.datetime.now(dt.UTC) + dt.timedelta(minutes=minutes) if minutes else None
    return {"capturing": bool(minutes), "until": deps.tracer.capture_until.isoformat() if deps.tracer.capture_until else None, "by": user.username}


@router.get("/observability/status")
async def status(deps: DepsDep, _: AnyUser) -> dict[str, Any]:
    """Whether debug capture is on (the UI shows a banner)."""
    until = deps.tracer.capture_until
    on = bool(until and until > dt.datetime.now(dt.UTC))
    return {"debug_capture": on, "until": until.isoformat() if on and until else None}


@router.get("/dashboard")
async def dashboard(s: Db, deps: DepsDep, _: AdminUser) -> dict[str, Any]:
    """Index and Wiki status, jobs, queries and cache at a glance."""
    iv = (await s.execute(select(IndexVersion).where(IndexVersion.status == "active"))).scalars().first()
    sp = (await s.execute(select(WikiSpace))).scalars().first()
    wiki = {"revision": sp.wiki_revision if sp else 0, "pages": (await s.execute(select(func.count()).select_from(WikiDocument))).scalar() or 0,
            "live": (await s.execute(select(func.count()).select_from(WikiDocument).where(WikiDocument.indexed_version_id.is_not(None)))).scalar() or 0,
            "stale": (await s.execute(select(func.count()).select_from(WikiDocument).where(WikiDocument.stale.is_(True)))).scalar() or 0}
    jobs = {st: n for st, n in (await s.execute(select(BackgroundJob.status, func.count()).group_by(BackgroundJob.status))).all()}
    runs = (await s.execute(select(func.count()).select_from(QueryRun))).scalar() or 0
    last_eval = (await s.execute(select(EvaluationRun).where(EvaluationRun.mode == "pair").order_by(EvaluationRun.created_at.desc()))).scalars().first()
    return {"index": {"id": iv.id, "number": iv.number, "namespace": iv.namespace, "counts": iv.counts} if iv else None, "wiki": wiki, "jobs": jobs,
            "queries": runs, "cache": {"enabled": deps.config.cache_enabled}, "last_comparison": last_eval.id if last_eval else None}


@router.get("/spend")
async def spend(deps: DepsDep, _: AdminUser) -> dict[str, Any]:
    """Money spent on paid providers against the hard cap (price assumptions are flagged as estimated)."""
    from app.adapters.budget import SpendGuard  # noqa: PLC0415

    guard = deps.spend_guard or SpendGuard(deps.sessions, lambda: deps.config.spend_cap_usd)
    return {**(await guard.summary()), "guard_active": deps.spend_guard is not None}
