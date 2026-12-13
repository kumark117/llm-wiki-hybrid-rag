"""Shared fixtures: an in-memory database and a container full of fakes."""
from __future__ import annotations

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.api.main import create_app
from app.bootstrap import build_deps
from app.config import RuntimeConfig, Settings
from app.container import Deps
from app.db.schema import create_schema
from app.identity.service import ensure_user

ADMIN_PW, USER_PW = "admin-pass-for-tests", "user-pass-for-tests"


@pytest_asyncio.fixture
async def deps() -> Deps:
    s = Settings(DATABASE_URL="sqlite+aiosqlite:///:memory:", APP_ADMIN_PASSWORD=ADMIN_PW, APP_USER_PASSWORD=USER_PW,
                 _env_file=None)  # type: ignore[call-arg]
    d = build_deps(s, RuntimeConfig())
    await create_schema(d.engine)
    async with d.sessions() as ses:
        await ensure_user(ses, "admin", ADMIN_PW, "admin")
        await ensure_user(ses, "user", USER_PW, "user")
        await ses.commit()
    yield d
    await d.engine.dispose()


@pytest_asyncio.fixture
async def client(deps: Deps):
    app = create_app(deps)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


async def login(client: AsyncClient, who: str = "admin") -> dict[str, str]:
    """Log in and return headers carrying the CSRF token (cookie stays in the client)."""
    pw = ADMIN_PW if who == "admin" else USER_PW
    r = await client.post("/api/v1/auth/login", json={"username": who, "password": pw})
    assert r.status_code == 200, r.text
    return {"x-csrf-token": r.json()["csrf_token"]}


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"
