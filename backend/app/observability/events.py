"""In-process event bus for live progress and log tails (SSE). Redis pub/sub replaces it across processes (UNVERIFIED).

Events may be lost; status is always re-read from PostgreSQL.
"""
from __future__ import annotations

import asyncio
from collections import defaultdict
from collections.abc import AsyncIterator
from typing import Any


class EventBus:
    """Fan-out of dict events by channel to bounded per-subscriber queues (slow subscribers drop events)."""

    def __init__(self) -> None:
        self.subs: dict[str, list[asyncio.Queue[dict[str, Any]]]] = defaultdict(list)

    def publish(self, channel: str, event: dict[str, Any]) -> None:
        """Deliver to every subscriber; never blocks or raises."""
        for q in list(self.subs.get(channel, [])):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                pass

    async def subscribe(self, channel: str) -> AsyncIterator[dict[str, Any]]:
        """Async iterator of events. Cleans up on close."""
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=500)
        self.subs[channel].append(q)
        try:
            while True:
                yield await q.get()
        finally:
            self.subs[channel].remove(q)
