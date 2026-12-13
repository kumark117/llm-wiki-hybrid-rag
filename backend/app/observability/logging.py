"""Structured JSON logs with redaction and a bounded, non-blocking sink queue (OBS-002)."""
from __future__ import annotations

import json
import logging
import sys
import time
from collections import deque
from collections.abc import Callable
from typing import Any

from app.observability import ids
from app.observability.redact import Redactor


class LogBuffer:
    """Bounded in-memory queue. Drops debug entries first and counts drops."""

    def __init__(self, maxlen: int = 5000) -> None:
        self.maxlen = maxlen
        self.items: deque[dict[str, Any]] = deque()
        self.dropped = 0
        self.listeners: list[Callable[[dict[str, Any]], None]] = []

    def push(self, rec: dict[str, Any]) -> None:
        """Add a record; never blocks and never raises."""
        if len(self.items) >= self.maxlen:
            for i, r in enumerate(self.items):
                if r["severity"] == "DEBUG":
                    del self.items[i]
                    break
            else:
                self.items.popleft()
            self.dropped += 1
        self.items.append(rec)
        for fn in list(self.listeners):
            try:
                fn(rec)
            except Exception:  # noqa: BLE001 - a listener must never break logging
                self.listeners.remove(fn)

    def drain(self) -> list[dict[str, Any]]:
        """Remove and return all queued records (for batch writing to PostgreSQL)."""
        out = list(self.items)
        self.items.clear()
        return out


class JsonHandler(logging.Handler):
    """Formats records as redacted JSON lines, to a stream and to the buffer."""

    def __init__(self, redactor: Redactor, buffer: LogBuffer, stream: Any = None) -> None:
        super().__init__()
        self.redactor, self.buffer, self.stream = redactor, buffer, stream

    def emit(self, record: logging.LogRecord) -> None:
        try:
            extra = {k: v for k, v in record.__dict__.items() if k.startswith("x_")}
            rec: dict[str, Any] = {
                "ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created)) + f".{int(record.msecs):03d}Z",
                "severity": record.levelname,
                "component": record.name,
                "message": self.redactor.text(record.getMessage()),
                **ids.current(),
                **{k[2:]: self.redactor.data(v) for k, v in extra.items()},
            }
            if record.exc_info and record.exc_info[1]:
                rec["error"] = self.redactor.text(repr(record.exc_info[1]))
            self.buffer.push(rec)
            if self.stream is not None:
                self.stream.write(json.dumps(rec, default=str) + "\n")
        except Exception:  # noqa: BLE001
            self.handleError(record)


def setup_logging(redactor: Redactor, buffer: LogBuffer, *, stream: Any = sys.stdout, level: int = logging.INFO) -> None:
    """Install the JSON handler on the ``app`` logger (idempotent)."""
    log = logging.getLogger("app")
    log.handlers = [h for h in log.handlers if not isinstance(h, JsonHandler)]
    log.addHandler(JsonHandler(redactor, buffer, stream))
    log.setLevel(level)
    log.propagate = False
