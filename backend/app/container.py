"""Dependency container: holds the ports. Services receive it; they never build clients."""
from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.config import RuntimeConfig, Settings
from app.domain.ports import (
    Cache,
    ChatModel,
    EmbeddingProvider,
    Evaluator,
    JobQueue,
    JudgeModel,
    LexicalStore,
    Reranker,
    VectorStore,
)
from app.observability.events import EventBus
from app.observability.logging import LogBuffer
from app.observability.redact import Redactor
from app.observability.tracing import Tracer


@dataclass
class Deps:
    """Everything a service may use. Swap members for fakes in tests."""

    settings: Settings
    config: RuntimeConfig
    engine: AsyncEngine
    sessions: async_sessionmaker[AsyncSession]
    chat: ChatModel
    judge: JudgeModel
    embedder: EmbeddingProvider
    reranker: Reranker
    fallback_reranker: Reranker
    vector: VectorStore
    lexical: LexicalStore
    cache: Cache
    queue: JobQueue
    evaluator: Evaluator
    redactor: Redactor
    tracer: Tracer
    log_buffer: LogBuffer
    clock: Callable[[], dt.datetime] = field(default=lambda: dt.datetime.now(dt.UTC))
    prompts_dir: Path = Path(__file__).parent / "context" / "prompts"
    events: EventBus = field(default_factory=EventBus)
    process: str = "api"
    spend_guard: Any = None  # set by the real-provider wiring; None with fakes (nothing is spent)

    def now(self) -> dt.datetime:
        """Current time (injectable for tests)."""
        return self.clock()
