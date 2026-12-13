"""``wiki_audit``: one row per Wiki operation, written in the same transaction as the change (Appendix A §7.2.5).

Rows are append-only (database trigger). ``details`` holds counts, slugs, hashes and reasons, never page text.
"""
from __future__ import annotations

import logging
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.container import Deps
from app.db.models import WikiAudit
from app.observability import ids

log = logging.getLogger("app.wiki")
MAX_DETAIL_STRING = 300

OPERATIONS = frozenset("""create_wiki seed create_page edit publish chunk scan embed upsert activate_version links plan approve_plan
write_page verify approve reject archive restore delete mark_stale propose_new lint save_to_wiki search pick_pages follow_link
follow_citation""".split())


def _check_details(value: Any) -> None:
    """Guard against page text, secrets or golden answers leaking into ``details``."""
    if isinstance(value, str) and len(value) > MAX_DETAIL_STRING:
        raise ValueError("wiki_audit details must not carry page text")
    if isinstance(value, dict):
        for v in value.values():
            _check_details(v)
    elif isinstance(value, list):
        for v in value:
            _check_details(v)


def audit(s: AsyncSession, deps: Deps, operation: str, message: str, *, wiki_id: str | None = None, document_id: str | None = None,
          version_id: str | None = None, actor: str = "system", process: str = "api", status: str = "ok", job_id: str | None = None,
          run_id: str | None = None, build_id: str | None = None, duration_ms: int | None = None, model: str | None = None,
          input_tokens: int | None = None, output_tokens: int | None = None, details: dict[str, Any] | None = None) -> None:
    """Add one audit row to the caller's transaction (so the log cannot disagree with the data)."""
    if operation not in OPERATIONS:
        raise ValueError(f"unknown wiki_audit operation {operation!r}")
    _check_details(details or {})
    s.add(WikiAudit(wiki_id=wiki_id, document_id=document_id, version_id=version_id, operation=operation, actor=actor, process=process,
                    status=status, message=deps.redactor.text(message), request_id=ids.get("request_id"),
                    job_id=job_id or ids.get("job_id"), run_id=run_id or ids.get("run_id"), build_id=build_id, duration_ms=duration_ms,
                    model=model, input_tokens=input_tokens, output_tokens=output_tokens, details=deps.redactor.data(details or {})))


async def audit_separate(deps: Deps, operation: str, message: str, **kw: Any) -> None:
    """Write a row in its own transaction (failures and query-time reads). Never raises: it must not fail a query."""
    try:
        async with deps.sessions() as s:
            audit(s, deps, operation, message, **kw)
            await s.commit()
    except Exception as exc:  # noqa: BLE001
        log.warning("wiki_audit write failed", extra={"x_operation": operation, "x_error": repr(exc)})
