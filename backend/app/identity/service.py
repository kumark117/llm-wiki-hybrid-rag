"""Users, sessions, passwords and role checks."""
from __future__ import annotations

import datetime as dt
import hashlib
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import utcnow
from app.db.models import SessionRow, User
from app.domain.errors import Forbidden, Unauthenticated

_ph = PasswordHasher()
SESSION_HOURS = 12


def hash_password(pw: str) -> str:
    """Argon2id hash."""
    return _ph.hash(pw)


async def ensure_user(s: AsyncSession, username: str, password: str, role: str) -> User:
    """Create the user if missing; never overwrites an existing password."""
    u = (await s.execute(select(User).where(User.username == username))).scalar_one_or_none()
    if u is None:
        u = User(username=username, password_hash=hash_password(password), role=role)
        s.add(u)
        await s.flush()
    return u


def _tok_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()[:32]


async def login(s: AsyncSession, username: str, password: str) -> tuple[User, str, str]:
    """Verify credentials; return (user, session token, csrf token)."""
    u = (await s.execute(select(User).where(User.username == username))).scalar_one_or_none()
    try:
        if u is None:
            _ph.verify(_ph.hash("x"), "y")  # keep timing similar
        else:
            _ph.verify(u.password_hash, password)
    except VerifyMismatchError:
        u = None
    if u is None:
        raise Unauthenticated("Invalid username or password")
    token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
    s.add(SessionRow(id=_tok_hash(token), user_id=u.id, csrf_token=csrf,
                     expires_at=utcnow() + dt.timedelta(hours=SESSION_HOURS)))
    await s.flush()
    return u, token, csrf


async def resolve_session(s: AsyncSession, token: str | None) -> tuple[User, SessionRow]:
    """Find the user for a session cookie, or raise."""
    if not token:
        raise Unauthenticated("Login required")
    row = await s.get(SessionRow, _tok_hash(token))
    exp = row.expires_at if row else None
    if exp is not None and exp.tzinfo is None:
        exp = exp.replace(tzinfo=dt.UTC)
    if row is None or exp is None or exp < utcnow():
        raise Unauthenticated("Session expired")
    user = await s.get(User, row.user_id)
    if user is None:
        raise Unauthenticated("Unknown user")
    return user, row


async def logout(s: AsyncSession, token: str | None) -> None:
    """Delete the session."""
    if token and (row := await s.get(SessionRow, _tok_hash(token))):
        await s.delete(row)


def require_role(user: User, *roles: str) -> None:
    """Backend authorization (hiding UI controls is not authorization)."""
    if user.role not in roles:
        raise Forbidden(f"Requires role: {', '.join(roles)}")
