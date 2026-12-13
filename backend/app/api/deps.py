"""FastAPI dependencies: container, DB session, authentication, CSRF."""
from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.container import Deps
from app.db.models import SessionRow, User
from app.domain.errors import Forbidden
from app.identity import service as ident

SAFE = {"GET", "HEAD", "OPTIONS"}
COOKIE = "session"


def get_deps(request: Request) -> Deps:
    return request.app.state.deps  # type: ignore[no-any-return]


DepsDep = Annotated[Deps, Depends(get_deps)]


async def db(deps: DepsDep) -> AsyncIterator[AsyncSession]:
    """One transaction per request: commit on success, roll back on error."""
    async with deps.sessions() as s:
        try:
            yield s
            await s.commit()
        except BaseException:
            await s.rollback()
            raise


Db = Annotated[AsyncSession, Depends(db)]


async def _auth(request: Request, s: Db) -> tuple[User, SessionRow]:
    user, row = await ident.resolve_session(s, request.cookies.get(COOKIE))
    if request.method not in SAFE and request.headers.get("x-csrf-token") != row.csrf_token:
        raise Forbidden("Missing or invalid CSRF token")
    return user, row


async def current_user(auth: Annotated[tuple[User, SessionRow], Depends(_auth)]) -> User:
    return auth[0]


def role_required(*roles: str) -> Callable[..., User]:
    async def dep(user: Annotated[User, Depends(current_user)]) -> User:
        ident.require_role(user, *roles)
        return user

    return dep  # type: ignore[return-value]


AnyUser = Annotated[User, Depends(current_user)]
AdminUser = Annotated[User, Depends(role_required("admin"))]
