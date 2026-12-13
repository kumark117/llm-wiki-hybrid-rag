"""Run a query: create the run record, drive the graph, stream events, save failures."""
from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from typing import Any

from sqlalchemy import update

from app.container import Deps
from app.db.models import Conversation, QueryRun
from app.domain.errors import AppError, ValidationFailed
from app.domain.tokens import count_tokens
from app.observability import ids
from app.rag.graph import build_graph
from app.rag.history import check_conversation
from app.rag.state import QueryOptions

log = logging.getLogger("app.rag")


def validate_question(deps: Deps, question: str, cfg_tokens: int) -> str:
    """Reject empty or over-long questions (the question slot is ≤ 600 tokens)."""
    q = question.strip()
    if not q:
        raise ValidationFailed("Question is empty")
    if count_tokens(q) > cfg_tokens:
        raise ValidationFailed(f"Question is too long (limit {cfg_tokens} tokens)")
    return q


async def stream_query(deps: Deps, user_id: str, question: str, options: QueryOptions | None = None) -> AsyncIterator[dict[str, Any]]:
    """Yield ``{event, data}`` dicts: run (first, carries run_id), stage, token, then result or error."""
    options = options or QueryOptions()
    cfg = options.cfg or deps.config
    question = validate_question(deps, question, cfg.question_tokens)
    run_id = ids.new_id()
    if options.conversation_id:
        await check_conversation(deps, options.conversation_id, user_id)
    async with deps.sessions() as s:
        if not options.conversation_id and options.extra.get("conversation", True) and user_id != "evaluation":
            conv = Conversation(user_id=user_id, title=question[:80])
            s.add(conv)
            await s.flush()
            options.conversation_id = conv.id
        s.add(QueryRun(id=run_id, user_id=user_id, question=question, conversation_id=options.conversation_id, status="running",
                       retrieval_mode=options.mode or cfg.retrieval_mode, config_fingerprint=cfg.fingerprint(), model=cfg.answer_model,
                       trace_id=ids.get("trace_id") or "", request_id=ids.get("request_id") or ""))
        await s.commit()
    yield {"event": "run", "data": {"run_id": run_id, "trace_id": ids.get("trace_id"), "conversation_id": options.conversation_id}}
    graph = build_graph(deps)
    final: dict[str, Any] | None = None
    with ids.bind(run_id=run_id):
        try:
            async with deps.tracer.span("rag.query", "rag", run_id=run_id, **({"question": question} if deps.tracer.capturing else {})):
                async for mode, chunk in graph.astream({"run_id": run_id, "user_id": user_id, "question": question, "options": options,
                                                        "warnings": [], "timings": {}}, stream_mode=["custom", "values"]):
                    if mode == "custom":
                        yield chunk
                    elif isinstance(chunk, dict) and chunk.get("result") and "answer" in chunk.get("result", {}):
                        final = chunk["result"]
                log.info("query completed", extra={"x_status": (final or {}).get("status"), "x_mode": (final or {}).get("mode"),
                                                   "x_citations": len((final or {}).get("citations", []))})
        except Exception as exc:  # noqa: BLE001 - the run is saved as failed, then reported
            msg = deps.redactor.text(exc.message if isinstance(exc, AppError) else f"{type(exc).__name__}: {exc}")
            log.error("query failed", exc_info=exc)
            async with deps.sessions() as s:
                await s.execute(update(QueryRun).where(QueryRun.id == run_id).values(status="failed", warnings=[msg]))
                await s.commit()
            yield {"event": "error", "data": {"run_id": run_id, "code": getattr(exc, "code", "internal_error"), "message": msg}}
            return
    assert final is not None
    if options.conversation_id:
        async with deps.sessions() as s:
            conv = await s.get(Conversation, options.conversation_id)
            if conv is not None:
                conv.updated_at = deps.now()
                await s.commit()
    yield {"event": "result", "data": {**final, "conversation_id": options.conversation_id}}


async def run_query(deps: Deps, user_id: str, question: str, options: QueryOptions | None = None) -> dict[str, Any]:
    """Run to completion and return the final result dict, or raise the error."""
    result: dict[str, Any] | None = None
    async for ev in stream_query(deps, user_id, question, options):
        if ev["event"] == "result":
            result = ev["data"]
        elif ev["event"] == "error":
            raise AppError(ev["data"]["message"], {"run_id": ev["data"]["run_id"]})
    assert result is not None
    return result
