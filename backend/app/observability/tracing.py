"""Own spans (always on). Persisted to PostgreSQL in batches and passed to the TraceExporter port."""
from __future__ import annotations

import datetime as dt
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from app.domain.ports import TraceExporter
from app.observability import ids
from app.observability.redact import Redactor


class Tracer:
    """Creates spans nested through ``contextvars``. Never raises into the caller."""

    def __init__(self, redactor: Redactor, exporters: list[TraceExporter] | None = None, maxlen: int = 10000) -> None:
        self.redactor = redactor
        self.exporters = exporters or []
        self.buffer: list[dict[str, Any]] = []
        self.maxlen = maxlen
        self.dropped = 0
        self.capture_until: dt.datetime | None = None  # local debug flag: capture question/answer text (off by default)

    @property
    def capturing(self) -> bool:
        """True while the debug capture flag is on and not expired."""
        return bool(self.capture_until and self.capture_until > dt.datetime.now(dt.UTC))

    @asynccontextmanager
    async def span(self, name: str, component: str = "", **attrs: Any) -> AsyncIterator[dict[str, Any]]:
        """Time a block as a span. ``yield``s the attribute dict so callers can add fields."""
        trace_id = ids.get("trace_id") or ids.new_trace_id()
        span_id = ids.new_span_id()
        parent = ids.get("span_id")
        start = time.perf_counter()
        started = dt.datetime.now(dt.UTC)
        attributes: dict[str, Any] = dict(attrs)
        status = "ok"
        with ids.bind(trace_id=trace_id, span_id=span_id):
            try:
                yield attributes
            except BaseException as exc:
                status = "error"
                attributes["error"] = repr(exc)[:300]
                raise
            finally:
                rec = {
                    "id": span_id, "trace_id": trace_id, "parent_id": parent, "name": name, "component": component,
                    "status": status, "started_at": started, "duration_ms": (time.perf_counter() - start) * 1000,
                    "request_id": ids.get("request_id"), "run_id": ids.get("run_id"), "job_id": ids.get("job_id"),
                    "attributes": self.redactor.data(attributes),
                }
                self._emit(rec)

    def _emit(self, rec: dict[str, Any]) -> None:
        try:
            if len(self.buffer) >= self.maxlen:
                self.buffer.pop(0)
                self.dropped += 1
            self.buffer.append(rec)
            for e in self.exporters:
                e.export_span(rec)
        except Exception:  # noqa: BLE001 - observability must never fail a query
            self.dropped += 1

    def drain(self) -> list[dict[str, Any]]:
        out, self.buffer = self.buffer, []
        return out
