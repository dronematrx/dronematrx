"""Settings › System health, Settings › Plugins, Notifications (Sprint 9.2 D/E, 9.4)."""
from __future__ import annotations

import asyncio
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import RequirePermission, get_current_user
from app.db.session import get_db
from app.models.user import User
from app.services import notifications as notes
from app.services import plugins

router = APIRouter(tags=["system"])

can_view_system = RequirePermission("system.view")
can_view_plugins = RequirePermission("plugins.view")
can_manage_plugins = RequirePermission("plugins.manage")
can_view_notes = RequirePermission("notifications.view")


def _ip(request: Request) -> str | None:
    return request.client.host if request.client else None


# ------------------------------------------------------------------ system health

@router.get("/system/health")
async def system_health(request: Request, refresh: bool = False, user: User = Depends(can_view_system)) -> dict:
    svc = getattr(request.app.state, "health", None)
    if svc is None:
        return {"overall": "unknown", "checked_at": None, "components": [], "message": "health monitor not running"}
    if refresh or svc.last is None:
        return await asyncio.to_thread(svc.run_checks)
    return svc.last


# ------------------------------------------------------------------ plugins

class PluginPatch(BaseModel):
    enabled: bool | None = None
    config: dict | None = None
    confirm: bool = False


@router.get("/plugins")
def list_plugins(db: Session = Depends(get_db), user: User = Depends(can_view_plugins)) -> list[dict]:
    return [plugins.view(db, user.organization_id, p) for p in plugins.REGISTRY.values()]


@router.patch("/plugins/{key}")
def patch_plugin(key: str, payload: PluginPatch, request: Request, db: Session = Depends(get_db), user: User = Depends(can_manage_plugins)) -> dict:
    return plugins.update(db, user, key, payload.enabled, payload.config, payload.confirm, _ip(request))


@router.post("/plugins/{key}/validate")
def validate_plugin(key: str, payload: PluginPatch, user: User = Depends(can_manage_plugins)) -> dict:
    """Dry run of a configuration change (nothing is stored)."""
    p = plugins.get_plugin(key)
    return {"valid": True, "config": plugins.validate_config(p, payload.config or {})}


@router.post("/plugins/{key}/test")
async def test_plugin(key: str, request: Request, db: Session = Depends(get_db), user: User = Depends(can_view_plugins)) -> dict:
    return await asyncio.to_thread(plugins.run_test, db, user, key, _ip(request))


@router.get("/plugins/map_tiles/client-config")
def map_tiles_config(db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict:
    """What every map needs (any signed-in role): tile template, attribution, cache policy."""
    cfg = plugins.effective_config(db, user.organization_id, "map_tiles")
    return {"enabled": plugins.is_enabled(db, user.organization_id, "map_tiles"), "tile_url": cfg["tile_url"],
            "attribution": cfg["attribution"], "offline_prefetch": bool(cfg["offline_prefetch"]),
            "max_cached_tiles": int(cfg["max_cached_tiles"])}


# ------------------------------------------------------------------ notifications

class IdsIn(BaseModel):
    ids: list[uuid.UUID] = Field(max_length=500)
    read: bool = True


@router.get("/notifications")
def list_notifications(category: str | None = None, unread_only: bool = False, include_archived: bool = False,
                       start: datetime | None = None, end: datetime | None = None, after: datetime | None = None,
                       page: int = Query(1, ge=1), page_size: int = Query(30, ge=1, le=100),
                       db: Session = Depends(get_db), user: User = Depends(can_view_notes)) -> dict:
    return notes.list_for(db, user, category=category, unread_only=unread_only, include_archived=include_archived,
                          start=start, end=end, after=after, page=page, page_size=page_size)


@router.get("/notifications/unread-count")
def unread(db: Session = Depends(get_db), user: User = Depends(can_view_notes)) -> dict:
    return {"unread": notes.unread_count(db, user)}


@router.post("/notifications/read")
def mark_read(payload: IdsIn, db: Session = Depends(get_db), user: User = Depends(can_view_notes)) -> dict:
    return {"updated": notes.mark(db, user, payload.ids, payload.read), "unread": notes.unread_count(db, user)}


@router.post("/notifications/read-all")
def mark_all(db: Session = Depends(get_db), user: User = Depends(can_view_notes)) -> dict:
    return {"updated": notes.mark_all_read(db, user), "unread": 0}


@router.post("/notifications/archive")
def archive(payload: IdsIn, db: Session = Depends(get_db), user: User = Depends(can_view_notes)) -> dict:
    """Archive is per user (hides it from *your* list); the shared history is kept."""
    return {"updated": notes.archive(db, user, payload.ids), "unread": notes.unread_count(db, user)}
