"""Batch writer from the in-memory log/span buffers to PostgreSQL, retention pruning, and metrics queries (OBS-005, OBS-009)."""
from __future__ import annotations

import datetime as dt
from typing import Any

from sqlalchemy import delete, func, select

from app.container import Deps
from app.db.base import utcnow
from app.db.models import BackgroundJob, CacheEntry, EvaluationRun, LogEvent, QueryRun, SpanRow
from app.domain.models import Usage
from app.domain.pricing import cost_usd


def _parse_ts(value: str) -> dt.datetime:
    return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))


async def flush(deps: Deps) -> dict[str, int]:
    """Write buffered logs and spans in one transaction. Never raises: observability must not stall or fail anything."""
    logs, spans = deps.log_buffer.drain(), deps.tracer.drain()
    if not logs and not spans:
        return {"logs": 0, "spans": 0}
    try:
        async with deps.sessions() as s:
            for r in logs:
                extra = {k: v for k, v in r.items() if k not in ("ts", "severity", "component", "message", "request_id", "run_id", "job_id", "trace_id", "span_id")}
                s.add(LogEvent(ts=_parse_ts(r["ts"]), severity=r["severity"], component=r["component"][:64], message=r["message"], request_id=r.get("request_id"),
                               run_id=r.get("run_id"), job_id=r.get("job_id"), trace_id=r.get("trace_id"), data=extra))
            for sp in spans:
                s.add(SpanRow(id=sp["id"], trace_id=sp["trace_id"], parent_id=sp["parent_id"], name=sp["name"], component=sp["component"], status=sp["status"],
                              started_at=sp["started_at"], duration_ms=sp["duration_ms"], request_id=sp["request_id"], run_id=sp["run_id"], job_id=sp["job_id"],
                              attributes=sp["attributes"]))
            await s.commit()
    except Exception:  # noqa: BLE001 - put nothing back: a failing sink must not grow memory
        return {"logs": 0, "spans": 0, "error": 1}  # type: ignore[dict-item]
    return {"logs": len(logs), "spans": len(spans)}


async def prune(deps: Deps) -> dict[str, int]:
    """Retention: logs 7 days, spans 30 days (settings). Run records are kept until deleted."""
    now = utcnow()
    async with deps.sessions() as s:
        a = await s.execute(delete(LogEvent).where(LogEvent.ts < now - dt.timedelta(days=deps.config.log_retention_days)))
        b = await s.execute(delete(SpanRow).where(SpanRow.started_at < now - dt.timedelta(days=deps.config.span_retention_days)))
        await s.commit()
    return {"logs": a.rowcount or 0, "spans": b.rowcount or 0}


def percentile(values: list[float], p: float) -> float | None:
    """Linear-interpolated percentile (PostgreSQL ``percentile_cont`` equivalent on SQLite)."""
    if not values:
        return None
    v = sorted(values)
    k = (len(v) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (k - lo)


async def metrics(deps: Deps, hours: int = 24) -> dict[str, Any]:
    """Health cards: latency p50/p95, retrieval latency, tokens and cost, cache hit rate, job failures, evaluation trend."""
    since = utcnow() - dt.timedelta(hours=hours)
    async with deps.sessions() as s:
        def lat(name: str) -> Any:
            return select(SpanRow.duration_ms).where(SpanRow.name == name, SpanRow.started_at >= since)

        out: dict[str, Any] = {"window_hours": hours, "latency_ms": {}}
        for name in ("rag.query", "rag.retrieve_repo", "rag.retrieve_wiki", "rag.rerank", "rag.generate"):
            vals = [float(x) for x in (await s.execute(lat(name))).scalars()]
            out["latency_ms"][name] = {"count": len(vals), "p50": percentile(vals, 0.5), "p95": percentile(vals, 0.95)}
        runs = list((await s.execute(select(QueryRun).where(QueryRun.created_at >= since))).scalars())
        tokens = {"input": 0, "output": 0, "thinking": 0}
        usd = 0.0
        for r in runs:
            u = r.usage or {}
            tokens["input"] += u.get("input_tokens", 0)
            tokens["output"] += u.get("output_tokens", 0)
            tokens["thinking"] += u.get("thinking_tokens", 0)
            usd += cost_usd(r.model, Usage(**{k: v for k, v in u.items() if k in Usage.model_fields}))
        out["queries"] = {"count": len(runs), "failed": sum(r.status == "failed" for r in runs), "partial": sum(r.status == "partial" for r in runs),
                          "abstained": sum(r.status == "abstained" for r in runs)}
        out["tokens"], out["cost_usd"] = tokens, round(usd, 5)
        states = {k: sum(r.cache_status == k for r in runs) for k in ("hit", "miss", "bypass", "expired", "invalidated")}
        eligible = states["hit"] + states["miss"] + states["expired"] + states["invalidated"]
        out["cache"] = {**states, "hit_rate": (states["hit"] / eligible) if eligible else None}
        jobs = (await s.execute(select(BackgroundJob.status, func.count()).where(BackgroundJob.created_at >= since).group_by(BackgroundJob.status))).all()
        out["jobs"] = {st: n for st, n in jobs}
        ev = (await s.execute(select(EvaluationRun).where(EvaluationRun.mode != "pair", EvaluationRun.status == "done").order_by(EvaluationRun.created_at.desc()).limit(10))).scalars()
        out["evaluation_trend"] = [{"run_id": e.id, "mode": e.mode, "recall": (e.aggregate.get("context_recall") or {}).get("mean"),
                                    "faithfulness": (e.aggregate.get("faithfulness") or {}).get("mean")} for e in ev]
        out["cache_entries"] = (await s.execute(select(func.count()).select_from(CacheEntry))).scalar() or 0
    out["log_buffer"] = {"queued": len(deps.log_buffer.items), "dropped": deps.log_buffer.dropped}
    out["spans_dropped"] = deps.tracer.dropped
    return out


def build_tree(spans: list[SpanRow]) -> list[dict[str, Any]]:
    """Span tree for the waterfall (the recursive-CTE equivalent, done in Python so it also works on SQLite)."""
    by_parent: dict[str | None, list[SpanRow]] = {}
    ids = {sp.id for sp in spans}
    for sp in sorted(spans, key=lambda x: x.started_at):
        by_parent.setdefault(sp.parent_id if sp.parent_id in ids else None, []).append(sp)

    def node(sp: SpanRow, depth: int) -> dict[str, Any]:
        return {"id": sp.id, "name": sp.name, "component": sp.component, "status": sp.status, "started_at": sp.started_at.isoformat(), "duration_ms": sp.duration_ms,
                "depth": depth, "attributes": sp.attributes, "children": [node(c, depth + 1) for c in by_parent.get(sp.id, [])]}

    return [node(r, 0) for r in by_parent.get(None, [])]
