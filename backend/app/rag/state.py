"""Typed state of the query graph (§7.3)."""
from __future__ import annotations

import operator
from dataclasses import dataclass, field
from typing import Annotated, Any, TypedDict

from app.config import RuntimeConfig
from app.context.assembly import Assembly
from app.domain.models import AgentResult, Candidate, ChatResponse
from app.retrieval.common import QueryContext


@dataclass
class QueryOptions:
    """Per-run options. Evaluation pins ``snapshot`` and ``index_version_id`` and bypasses cache and recording of feedback."""

    mode: str | None = None  # vector_only | hybrid; None = configured default
    snapshot: list[dict[str, str]] | None = None
    index_version_id: str | None = None
    conversation_id: str | None = None
    use_cache: bool = True
    cfg: RuntimeConfig | None = None  # full override (evaluation toggles)
    extra: dict[str, Any] = field(default_factory=dict)


def _merge(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    return {**a, **b}


class QState(TypedDict, total=False):
    run_id: str
    user_id: str
    question: str
    standalone: str
    cfg: RuntimeConfig
    mode: str
    options: QueryOptions
    qctx: QueryContext
    history: list[dict[str, str]]
    history_info: dict[str, Any]
    cache_status: str
    cached: dict[str, Any] | None
    repo: AgentResult
    wiki: AgentResult
    kept: list[Candidate]
    dropped_dups: list[Candidate]
    ranked: list[Candidate]
    used_fallback: bool
    assembly: Assembly
    abstained: bool
    response: ChatResponse | None
    answer: str
    citations: list[dict[str, Any]]
    status: str
    result: dict[str, Any]
    warnings: Annotated[list[str], operator.add]
    timings: Annotated[dict[str, Any], _merge]
