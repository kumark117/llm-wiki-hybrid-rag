"""Result cache (CACHE-001..008). Off in M1: every run records ``bypass``. Completed in M2.1."""
from __future__ import annotations

from typing import Any

from app.container import Deps
from app.rag.state import QState


async def lookup(deps: Deps, state: QState) -> dict[str, Any]:
    """M1: caching is off."""
    return {"cache_status": "bypass", "cached": None}


async def store(deps: Deps, state: QState, status: str, warnings: list[str], answer: str, citations: list[dict[str, Any]]) -> None:
    """M1: nothing is stored."""
    return None
