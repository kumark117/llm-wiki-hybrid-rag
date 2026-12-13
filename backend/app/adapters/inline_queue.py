"""JobQueue that keeps ids in memory. A worker loop (or a test) takes them and runs the handler."""
from __future__ import annotations

from typing import Any


class InlineJobQueue:
    """In-memory queue. ``popped`` mimics a broker the reconciler can compare with PostgreSQL."""

    def __init__(self) -> None:
        self.items: list[tuple[str, str, dict[str, Any]]] = []
        self.down = False

    async def enqueue(self, queue: str, job_id: str, payload: dict[str, Any]) -> None:
        if self.down:
            raise ConnectionError("queue down")
        self.items.append((queue, job_id, payload))

    async def pending_ids(self) -> set[str]:
        return {j for _, j, _ in self.items}

    def take(self) -> tuple[str, str, dict[str, Any]] | None:
        return self.items.pop(0) if self.items else None
