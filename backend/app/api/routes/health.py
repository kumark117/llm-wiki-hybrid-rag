"""Liveness and readiness."""
from __future__ import annotations

from fastapi import APIRouter
from sqlalchemy import text

from app.api.deps import DepsDep

public_router = APIRouter(tags=["health"])


@public_router.get("/health")
async def health() -> dict[str, str]:
    """Liveness: the process is up."""
    return {"status": "ok"}


@public_router.get("/health/ready")
async def ready(deps: DepsDep) -> dict[str, object]:
    """Readiness: report each dependency."""
    checks: dict[str, str] = {}
    try:
        async with deps.sessions() as s:
            await s.execute(text("select 1"))
        checks["database"] = "ok"
    except Exception as exc:  # noqa: BLE001
        checks["database"] = f"down: {type(exc).__name__}"
    try:
        await deps.cache.get("health")
        checks["cache"] = "ok"
    except Exception as exc:  # noqa: BLE001
        checks["cache"] = f"down: {type(exc).__name__}"
    return {"status": "ok" if all(v == "ok" for v in checks.values()) else "degraded", "checks": checks}
