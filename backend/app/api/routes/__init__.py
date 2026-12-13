"""Router registry. Each milestone adds modules here."""
from __future__ import annotations

import importlib

from fastapi import FastAPI

MODULES = ["health", "auth", "settings", "ingestion", "jobs", "wiki", "evaluation", "query", "observability"]  # later milestones add more


def register(app: FastAPI) -> None:
    """Include every router module under /api/v1 (health is outside the prefix)."""
    for name in MODULES:
        mod = importlib.import_module(f"app.api.routes.{name}")
        if hasattr(mod, "public_router"):
            app.include_router(mod.public_router)
        if hasattr(mod, "router"):
            app.include_router(mod.router, prefix="/api/v1")
