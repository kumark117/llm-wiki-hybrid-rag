"""Alembic environment (async). The URL comes from DATABASE_URL, never from the ini file."""
import asyncio
import os

from sqlalchemy.ext.asyncio import create_async_engine

from alembic import context
from app.config import Settings
from app.db import models  # noqa: F401
from app.db.base import Base

target_metadata = Base.metadata


def _url() -> str:
    return os.environ.get("ALEMBIC_URL") or Settings().database_url


def _run(connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata, render_as_batch=True)
    with context.begin_transaction():
        context.run_migrations()


async def _online() -> None:
    engine = create_async_engine(_url())
    async with engine.connect() as conn:
        await conn.run_sync(_run)
    await engine.dispose()


if context.is_offline_mode():
    context.configure(url=_url(), target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    asyncio.run(_online())
