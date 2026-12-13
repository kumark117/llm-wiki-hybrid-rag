"""Worker loop. ``run_pending`` drains the in-memory queue; the SAQ worker (UNVERIFIED) calls ``run_job`` the same way."""
from __future__ import annotations

import asyncio
import contextlib

from app.container import Deps
from app.jobs.reconciler import reconcile
from app.jobs.runner import run_job
from app.observability.sink import flush, prune


def load_handlers() -> None:
    """Import every module that registers job handlers."""
    import app.evaluation.comparison  # noqa: F401, PLC0415
    import app.evaluation.user_eval  # noqa: F401, PLC0415
    import app.ingestion.cleanup  # noqa: F401, PLC0415
    import app.ingestion.pipeline  # noqa: F401, PLC0415
    import app.wiki.builder  # noqa: F401, PLC0415
    import app.wiki.indexer  # noqa: F401, PLC0415
    import app.wiki.upkeep  # noqa: F401, PLC0415


async def run_pending(deps: Deps, limit: int = 1000) -> int:
    """Run queued jobs from an in-memory queue until empty. Returns how many were taken."""
    load_handlers()
    n = 0
    take = getattr(deps.queue, "take", None)
    while take is not None and n < limit and (item := take()) is not None:
        await run_job(deps, item[1])
        n += 1
    return n


class LocalWorker:
    """Background asyncio task that runs queued jobs inside the API process (demo mode without Redis)."""

    def __init__(self, deps: Deps, interval: float = 0.2) -> None:
        self.deps, self.interval, self.task = deps, interval, None

    def start(self) -> None:
        self.task = asyncio.create_task(self._loop())

    async def _loop(self) -> None:
        from app.wiki.upkeep import schedule_tick  # noqa: PLC0415

        await reconcile(self.deps)  # recover jobs left over from a previous run
        await schedule_tick(self.deps)  # one catch-up model lint if the laptop was off when it was due
        ticks = 0
        while True:
            await run_pending(self.deps)
            ticks += 1
            await flush(self.deps)  # logs and spans to PostgreSQL in batches
            if ticks % 4500 == 0:
                await prune(self.deps)
            if ticks % 25 == 0:
                await reconcile(self.deps)
            if ticks % 300 == 0:
                await schedule_tick(self.deps)
            await asyncio.sleep(self.interval)

    async def stop(self) -> None:
        if self.task:
            self.task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.task
