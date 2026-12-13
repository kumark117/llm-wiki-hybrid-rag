"""Create the schema directly (tests, dev). Production uses Alembic, which calls the same pieces."""
from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import models  # noqa: F401  (register tables)
from app.db.base import Base
from app.db.triggers import install_triggers


async def create_schema(engine: AsyncEngine) -> None:
    """Create all tables and triggers."""
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(install_triggers)
