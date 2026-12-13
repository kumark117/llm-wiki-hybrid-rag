"""Graph nodes for conversation history and question normalisation (RAG-011)."""
from __future__ import annotations

import re
from typing import Any

from sqlalchemy import select

from app.container import Deps
from app.context.history import fit_history, standalone_request, summary_request
from app.db.models import Conversation, QueryRun
from app.domain.errors import Forbidden, NotFound
from app.rag.state import QState


async def check_conversation(deps: Deps, conversation_id: str, user_id: str) -> Conversation:
    """Ownership check: no user can open another's thread."""
    async with deps.sessions() as s:
        conv = await s.get(Conversation, conversation_id)
    if conv is None:
        raise NotFound("Conversation not found")
    if conv.user_id != user_id:
        raise Forbidden("Not your conversation")
    return conv


async def load_history(deps: Deps, state: QState) -> dict[str, Any]:
    """Load the thread, fit it to the history budget and fold older turns into the summary."""
    cid = state["options"].conversation_id
    empty = {"history": [], "history_info": {"turns": 0, "tokens": 0, "summary": False}}
    if not cid:
        return empty
    conv = await check_conversation(deps, cid, state["user_id"])
    async with deps.sessions() as s:
        runs = (await s.execute(select(QueryRun).where(QueryRun.conversation_id == cid, QueryRun.id != state["run_id"], QueryRun.answer != "",
                                                        QueryRun.status.in_(["ok", "partial", "abstained"])).order_by(QueryRun.created_at))).scalars().all()
    turns = [{"run_id": r.id, "question": r.standalone_question or r.question, "answer": r.answer} for r in runs]
    if not turns:
        return empty
    pending = [t for t in turns if conv.summary_through_run_id is None or t["run_id"] not in {x["run_id"] for x in turns[: next((i for i, y in enumerate(turns) if y["run_id"] == conv.summary_through_run_id), -1) + 1]}]
    messages, overflow, info = fit_history(pending, conv.summary, state["cfg"].history_tokens)
    warnings: list[str] = []
    if overflow:
        try:
            resp = await deps.chat.complete(summary_request(conv.summary, overflow, state["cfg"]))
            async with deps.sessions() as s:
                c = await s.get(Conversation, cid)
                assert c is not None
                c.summary, c.summary_through_run_id = resp.text.strip(), overflow[-1]["run_id"]
                await s.commit()
            messages, _, info = fit_history(pending[len(overflow):], resp.text.strip(), state["cfg"].history_tokens)
        except Exception:  # noqa: BLE001 - history summary is best effort
            warnings.append("Conversation summary failed; older turns were left out")
    return {"history": messages, "history_info": info, "warnings": warnings}


async def normalize_question(deps: Deps, state: QState) -> dict[str, Any]:
    """Normalise whitespace; with history, rewrite the follow-up into a standalone question (before cache lookup and retrieval)."""
    q = re.sub(r"\s+", " ", state["question"]).strip()
    hist = state.get("history") or []
    if not hist:
        return {"standalone": q}
    try:
        resp = await deps.chat.complete(standalone_request(q, hist, state["cfg"]))
        out = re.sub(r"\s+", " ", resp.text).strip()
        return {"standalone": out or q}
    except Exception:  # noqa: BLE001
        return {"standalone": q, "warnings": ["The follow-up could not be rewritten; used as typed"]}
