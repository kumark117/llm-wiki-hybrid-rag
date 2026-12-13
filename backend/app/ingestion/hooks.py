"""Hooks run after a repository index becomes active (stale refresh, new-file proposals in M2.2)."""
from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable

from app.container import Deps

log = logging.getLogger("app.ingestion")
ActivationHook = Callable[[Deps, str, str], Awaitable[None]]
ACTIVATION_HOOKS: list[ActivationHook] = []


async def run_activation_hooks(deps: Deps, repository_id: str, version_id: str) -> None:
    """Run every registered hook; a failing hook never fails ingestion."""
    for hook in ACTIVATION_HOOKS:
        try:
            await hook(deps, repository_id, version_id)
        except Exception as exc:  # noqa: BLE001
            log.error("activation hook failed", extra={"x_hook": getattr(hook, "__name__", "?"), "x_error": repr(exc)})
