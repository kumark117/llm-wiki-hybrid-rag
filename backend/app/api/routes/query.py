"""Ask: POST /query streams SSE (or returns JSON); history, run detail, context manifest, feedback."""
from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel
from sqlalchemy import select

from app.api.deps import AnyUser, Db, DepsDep
from app.db.models import ContextManifestRow, Conversation, QueryFeedback, QueryRun, QuerySource
from app.domain.errors import Forbidden, NotFound
from app.rag.engine import run_query, stream_query, validate_question
from app.rag.state import QueryOptions

router = APIRouter(tags=["query"])


class QueryIn(BaseModel):
    question: str
    retrieval_mode: str | None = None
    conversation_id: str | None = None
    stream: bool | None = None


class FeedbackIn(BaseModel):
    helpful: bool
    reason: str = ""


def _sse(ev: dict[str, Any]) -> str:
    return f"event: {ev['event']}\ndata: {json.dumps(ev['data'], default=str)}\n\n"


@router.post("/query")
async def query(body: QueryIn, request: Request, deps: DepsDep, user: AnyUser) -> Any:
    """Ask a question. ``Accept: text/event-stream`` (or ``stream: true``) streams stages, tokens and the result; the first event carries run_id."""
    if body.retrieval_mode not in (None, "vector_only", "hybrid"):
        from app.domain.errors import ValidationFailed  # noqa: PLC0415

        raise ValidationFailed("retrieval_mode must be vector_only or hybrid")
    validate_question(deps, body.question, deps.config.question_tokens)
    opts = QueryOptions(mode=body.retrieval_mode, conversation_id=body.conversation_id, extra={"role": user.role})
    if body.stream or "text/event-stream" in request.headers.get("accept", ""):
        async def gen() -> AsyncIterator[str]:
            async for ev in stream_query(deps, user.id, body.question, opts):
                yield _sse(ev)
                if ev["event"] == "run":
                    yield ": keepalive\n\n"
        return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
    return JSONResponse(await run_query(deps, user.id, body.question, opts))


@router.get("/conversations")
async def conversations(s: Db, user: AnyUser, limit: int = 50, offset: int = 0) -> list[dict[str, Any]]:
    """Your own threads, most recently used first."""
    q = select(Conversation).where(Conversation.user_id == user.id).order_by(Conversation.updated_at.desc()).limit(min(limit, 200)).offset(offset)
    return [{"id": c.id, "title": c.title, "updated_at": c.updated_at.isoformat(), "has_summary": bool(c.summary)} for c in (await s.execute(q)).scalars()]


@router.get("/conversations/{conversation_id}")
async def conversation(conversation_id: str, s: Db, user: AnyUser) -> dict[str, Any]:
    """Open a thread (owner only)."""
    c = await s.get(Conversation, conversation_id)
    if c is None or c.user_id != user.id:
        raise NotFound("Conversation not found")
    runs = (await s.execute(select(QueryRun).where(QueryRun.conversation_id == c.id).order_by(QueryRun.created_at))).scalars()
    return {"id": c.id, "title": c.title, "summary": c.summary, "turns": [_run_view(r) for r in runs]}


def _run_view(r: QueryRun) -> dict[str, Any]:
    return {"run_id": r.id, "question": r.question, "standalone_question": r.standalone_question, "answer": r.answer, "status": r.status, "mode": r.retrieval_mode,
            "warnings": r.warnings, "timings": r.timings, "usage": r.usage, "cache_status": r.cache_status, "model": r.model,
            "conversation_id": r.conversation_id, "created_at": r.created_at.isoformat(), "trace_id": r.trace_id}


async def _own_run(s: Any, run_id: str, user: Any) -> QueryRun:
    r = await s.get(QueryRun, run_id)
    if r is None:
        raise NotFound("Run not found")
    if r.user_id != user.id and user.role != "admin":
        raise Forbidden("Not your run")
    return r


@router.get("/query")
async def my_history(s: Db, user: AnyUser, limit: int = 50, offset: int = 0) -> list[dict[str, Any]]:
    """Your own past questions, newest first."""
    q = select(QueryRun).where(QueryRun.user_id == user.id).order_by(QueryRun.created_at.desc()).limit(min(limit, 200)).offset(offset)
    return [_run_view(r) for r in (await s.execute(q)).scalars()]


@router.get("/query/{run_id}")
async def run_detail(run_id: str, s: Db, user: AnyUser) -> dict[str, Any]:
    """One run with its sources (owner or admin)."""
    r = await _own_run(s, run_id, user)
    srcs = (await s.execute(select(QuerySource).where(QuerySource.run_id == run_id).order_by(QuerySource.position))).scalars()
    return {**_run_view(r), "sources": [{"chunk_id": x.chunk_id, "source_type": x.source_type, "ref": x.ref, "cited": x.cited, "position": x.position} for x in srcs]}


@router.get("/query/{run_id}/context")
async def run_context(run_id: str, s: Db, user: AnyUser) -> dict[str, Any]:
    """The context manifest for the Context Inspector (owner or admin)."""
    await _own_run(s, run_id, user)
    row = await s.get(ContextManifestRow, run_id)
    if row is None:
        raise NotFound("No manifest for this run (it failed before assembly)")
    return row.manifest


@router.post("/query/{run_id}/feedback")
async def feedback(run_id: str, body: FeedbackIn, s: Db, user: AnyUser) -> dict[str, str]:
    """Helpful / not helpful with an optional reason (RAG-012)."""
    await _own_run(s, run_id, user)
    s.add(QueryFeedback(run_id=run_id, user_id=user.id, helpful=body.helpful, reason=body.reason))
    return {"status": "ok"}


# -- M2.2: user evaluation and Save to Wiki --------------------------------------------------------------------------
from app.evaluation import user_eval  # noqa: E402
from app.wiki import save as wiki_save  # noqa: E402


@router.post("/query/{run_id}/evaluate", status_code=202)
async def evaluate_run(run_id: str, deps: DepsDep, user: AnyUser) -> Any:
    """Queue (or reuse) an evaluation of this run's stored answer and contexts. Never re-retrieves."""
    return await user_eval.request_evaluation(deps, run_id, user.id, user.role)


@router.post("/query/{run_id}/save-to-wiki", status_code=201)
async def save_to_wiki(run_id: str, s: Db, deps: DepsDep, user: AnyUser) -> dict[str, str]:
    """Turn an answer into a draft Wiki page (needs admin approval to go live)."""
    return await wiki_save.save_answer(deps, s, run_id, user.id, user.role, user.username)


@router.get("/evaluations/{evaluation_id}")
async def evaluation_result(evaluation_id: str, s: Db, user: AnyUser) -> dict[str, Any]:
    """Status and result of a user evaluation (owner or admin)."""
    from app.db.models import EvaluationResult  # noqa: PLC0415

    row = await s.get(EvaluationResult, evaluation_id)
    if row is None:
        raise NotFound("Evaluation not found")
    if row.user_id != user.id and user.role != "admin":
        raise Forbidden("Not your evaluation")
    return user_eval.view(row)
