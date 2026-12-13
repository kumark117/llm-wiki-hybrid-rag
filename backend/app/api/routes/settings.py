"""Validated, versioned settings (CFG-003..006). Secrets never appear in responses."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, ValidationError
from sqlalchemy import select, update

from app.api.deps import AdminUser, Db, DepsDep
from app.config import RuntimeConfig
from app.db.models import ConfigurationVersion
from app.domain.errors import ValidationFailed

router = APIRouter(tags=["settings"])
REBUILD_FIELDS = {"embedding_model", "embedding_dimension"}  # need a rebuild: saved as pending (§7.6)


class SettingsIn(BaseModel):
    changes: dict[str, Any]
    reason: str = ""


@router.get("/settings")
async def get_settings(deps: DepsDep, s: Db, _: AdminUser) -> dict[str, Any]:
    """Current tunables, fingerprint, and any pending configuration. No secrets are included."""
    pending = (await s.execute(select(ConfigurationVersion).where(ConfigurationVersion.active.is_(False)).order_by(ConfigurationVersion.created_at.desc()))).scalars().first()
    return {"config": deps.config.model_dump(), "fingerprint": deps.config.fingerprint(),
            "pending": pending.config if pending else None}


@router.put("/settings")
async def put_settings(body: SettingsIn, deps: DepsDep, s: Db, user: AdminUser) -> dict[str, Any]:
    """Validate and save a new configuration version. Embedding changes are saved as pending until a rebuild."""
    unknown = set(body.changes) - set(RuntimeConfig.model_fields)
    if unknown:
        raise ValidationFailed("Unknown settings", {"unknown": sorted(unknown)})
    try:
        new = RuntimeConfig(**{**deps.config.model_dump(), **body.changes})
    except ValidationError as exc:
        raise ValidationFailed("Invalid settings", {"errors": [{"loc": list(e["loc"]), "msg": e["msg"]} for e in exc.errors()]}) from exc
    pending = bool(REBUILD_FIELDS & set(body.changes)) and any(getattr(new, f) != getattr(deps.config, f) for f in REBUILD_FIELDS)
    if pending:
        s.add(ConfigurationVersion(fingerprint=new.fingerprint(), config=new.model_dump(), change_reason=body.reason, active=False))
        return {"pending": True, "fingerprint": deps.config.fingerprint(), "message": "Saved as pending: run an index rebuild to apply it"}
    await s.execute(update(ConfigurationVersion).where(ConfigurationVersion.active.is_(True)).values(active=False))
    s.add(ConfigurationVersion(fingerprint=new.fingerprint(), config=new.model_dump(), change_reason=body.reason or f"changed by {user.username}", active=True))
    deps.config = new
    return {"pending": False, "fingerprint": new.fingerprint()}
