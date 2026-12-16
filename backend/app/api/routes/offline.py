"""Offline support (Sprint 10.4): snapshot for local storage + store-and-forward sync."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import RequirePermission
from app.db.session import get_db
from app.models.user import User
from app.services import offline_sync

router = APIRouter(prefix="/offline", tags=["offline"])
can_read = RequirePermission("missions.view")
can_sync = RequirePermission("offline.sync")


class OpIn(BaseModel):
    client_op_id: str = Field(min_length=8, max_length=80)
    kind: str = Field(max_length=40)
    occurred_at: str | None = Field(default=None, max_length=40)
    payload: dict = Field(default_factory=dict)


class SyncIn(BaseModel):
    ops: list[OpIn] = Field(max_length=200)


@router.get("/snapshot")
def snapshot(db: Session = Depends(get_db), user: User = Depends(can_read)) -> dict:
    return offline_sync.snapshot(db, user)


@router.post("/sync")
def sync(payload: SyncIn, request: Request, db: Session = Depends(get_db), user: User = Depends(can_sync)) -> dict:
    results = offline_sync.sync(db, user, [o.model_dump() for o in payload.ops], request.client.host if request.client else None)
    return {"results": results}
