"""Ports: the interfaces that services depend on. Adapters implement them (Appendix A §4.3)."""
from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from typing import Any, Protocol, runtime_checkable

from app.domain.models import Candidate, ChatRequest, ChatResponse


class ChatModel(Protocol):
    """Answer, planning, writing and lint model."""

    async def complete(self, request: ChatRequest) -> ChatResponse: ...

    def stream(self, request: ChatRequest) -> AsyncIterator[str]: ...


class JudgeModel(Protocol):
    """Evaluation judge (a different model from the generator)."""

    async def judge(self, prompt: str, *, schema_hint: str = "") -> str: ...


class EmbeddingProvider(Protocol):
    model: str
    dimension: int

    async def embed(self, texts: Sequence[str], *, kind: str = "document") -> list[list[float]]: ...


class Reranker(Protocol):
    name: str
    is_fallback: bool

    async def rerank(self, query: str, candidates: Sequence[Candidate]) -> list[tuple[Candidate, float]]: ...


class VectorStore(Protocol):
    async def upsert(self, namespace: str, items: Sequence[tuple[str, list[float], Mapping[str, Any]]]) -> None: ...

    async def query(
        self, namespace: str, vector: list[float], top_k: int, flt: Mapping[str, Any] | None = None
    ) -> list[tuple[str, float]]: ...

    async def count(self, namespace: str) -> int: ...

    async def delete_namespace(self, namespace: str) -> None: ...


class LexicalStore(Protocol):
    async def index(self, namespace: str, items: Sequence[tuple[str, str]]) -> None: ...

    async def search(self, namespace: str, query: str, top_k: int) -> list[tuple[str, float]]: ...

    async def delete_namespace(self, namespace: str) -> None: ...


JobHandler = Callable[[str, dict[str, Any]], Awaitable[None]]


class JobQueue(Protocol):
    async def enqueue(self, queue: str, job_id: str, payload: dict[str, Any]) -> None: ...

    async def pending_ids(self) -> set[str]: ...


class Cache(Protocol):
    async def get(self, key: str) -> str | None: ...

    async def set(self, key: str, value: str, ttl_seconds: int) -> None: ...

    async def delete(self, key: str) -> None: ...

    async def lock(self, key: str, ttl_seconds: int) -> bool: ...

    async def unlock(self, key: str) -> None: ...


class TraceExporter(Protocol):
    def export_span(self, span: Mapping[str, Any]) -> None: ...


class Evaluator(Protocol):
    """Scores one sample. RAGAS sits behind this port (Appendix A §9.2)."""

    name: str
    version: str

    async def score(self, sample: Mapping[str, Any], metrics: Sequence[str]) -> dict[str, float | None]: ...


@runtime_checkable
class Clock(Protocol):
    def now(self) -> Any: ...
