"""Login and logout (D12): server-side session cookie plus CSRF token."""
from __future__ import annotations

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel

from app.api.deps import COOKIE, AnyUser, Db, DepsDep
from app.identity import service as ident

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginIn(BaseModel):
    username: str
    password: str


@router.post("/login")
async def login(body: LoginIn, response: Response, s: Db, deps: DepsDep) -> dict[str, str]:
    """Create a session. The cookie is HttpOnly + SameSite=Strict; the CSRF token is returned in the body."""
    user, token, csrf = await ident.login(s, body.username, body.password)
    response.set_cookie(COOKIE, token, httponly=True, samesite="strict", max_age=ident.SESSION_HOURS * 3600, path="/")
    return {"username": user.username, "role": user.role, "csrf_token": csrf}


@router.post("/logout")
async def logout(request: Request, response: Response, s: Db, _: AnyUser) -> dict[str, str]:
    """End the session."""
    await ident.logout(s, request.cookies.get(COOKIE))
    response.delete_cookie(COOKIE, path="/")
    return {"status": "ok"}


@router.get("/me")
async def me(user: AnyUser) -> dict[str, str]:
    """Who am I."""
    return {"username": user.username, "role": user.role}
