"""Conversation history and question normalisation (CE-03, CE-15). History loading is completed in M2.2."""
from __future__ import annotations

import re
from typing import Any

from app.container import Deps
from app.rag.state import QState


async def load_history(deps: Deps, state: QState) -> dict[str, Any]:
    """No conversation yet: an empty history that enters the window (replaced by the real loader in M2.2)."""
    return {"history": [], "history_info": {"turns": 0, "tokens": 0, "summary": False}}


async def normalize_question(deps: Deps, state: QState) -> dict[str, Any]:
    """Normalise whitespace; the standalone rewrite for follow-ups is added with history in M2.2."""
    q = re.sub(r"\s+", " ", state["question"]).strip()
    return {"standalone": q}
