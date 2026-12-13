"""Request, run, job and trace identifiers carried in ``contextvars`` (Appendix A §10.1)."""
from __future__ import annotations

import contextvars
import secrets
import uuid
from collections.abc import Iterator
from contextlib import contextmanager

_vars: dict[str, contextvars.ContextVar[str | None]] = {
    n: contextvars.ContextVar(n, default=None) for n in ("request_id", "run_id", "job_id", "trace_id", "span_id")
}


def new_id() -> str:
    """A fresh opaque identifier."""
    return uuid.uuid4().hex


def new_trace_id() -> str:
    """A W3C-style 32 hex character trace id."""
    return secrets.token_hex(16)


def new_span_id() -> str:
    """A W3C-style 16 hex character span id."""
    return secrets.token_hex(8)


def get(name: str) -> str | None:
    """Current value of an id, or None."""
    return _vars[name].get()


def current() -> dict[str, str]:
    """All ids that are set right now."""
    return {k: v for k in _vars if (v := _vars[k].get())}


@contextmanager
def bind(**ids: str | None) -> Iterator[None]:
    """Set ids for the duration of a block."""
    tokens = [(_vars[k], _vars[k].set(v)) for k, v in ids.items() if v is not None]
    try:
        yield
    finally:
        for var, tok in reversed(tokens):
            var.reset(tok)


def traceparent() -> str:
    """Serialise the current trace context so it can cross the queue (job payload)."""
    return f"00-{get('trace_id') or new_trace_id()}-{get('span_id') or new_span_id()}-01"


def parse_traceparent(value: str | None) -> tuple[str, str] | None:
    """Return (trace_id, parent_span_id) from a traceparent string."""
    if not value:
        return None
    parts = value.split("-")
    return (parts[1], parts[2]) if len(parts) == 4 else None
