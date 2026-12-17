"""API key management, and the identity of the calling credential."""
from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1.deps import Principal, Require, authenticate, client_ip
from app.api.v1.schemas import ApiKeyCreatedOut, ApiKeyCreateIn, ApiKeyOut, Item, Page, Paging, RotateIn, WhoAmIOut, errors, paginate
from app.core.config import get_settings
from app.core.permissions import permissions_for
from app.db.session import get_db
from app.models.organization import Organization
from app.models.sprint11 import ApiKey
from app.services import api_keys

router = APIRouter(tags=["API keys"])
can_list = Require("api_keys.manage", users_only=True)
can_manage = Require("api_keys.manage", users_only=True, sensitive=True)


def _out(k: ApiKey) -> dict:
    return {"id": k.id, "name": k.name, "prefix": f"{api_keys.KEY_PREFIX}{k.prefix}", "role": k.role, "state": api_keys.state(k),
            "owner_email": k.owner.email if k.owner else None, "rate_limit_per_min": k.rate_limit_per_min or get_settings().PUBLIC_API_RATE_PER_MIN,
            "created_at": k.created_at, "expires_at": k.expires_at, "revoked_at": k.revoked_at, "last_used_at": k.last_used_at,
            "request_count": k.request_count, "rotated_from_id": k.rotated_from_id}


@router.get("/me", response_model=Item[WhoAmIOut], responses=errors(), summary="Describe the calling credential")
def who_am_i(p: Principal = Depends(authenticate), db: Session = Depends(get_db)):
    """A good first request: shows which organization and role the credential acts for."""
    k = p.api_key
    return Item(data=WhoAmIOut(
        organization_id=p.organization_id, fleet_id=p.organization_id, organization_name=db.get(Organization, p.organization_id).name,
        authenticated_with="api_key" if k else "user_token", api_key_name=k.name if k else None, role=p.role, permissions=permissions_for(p.role),
        rate_limit_per_min=(k.rate_limit_per_min if k else None) or get_settings().PUBLIC_API_RATE_PER_MIN))


@router.post("/api-keys", status_code=201, response_model=Item[ApiKeyCreatedOut], responses=errors(409), summary="Create an API key")
def create_key(body: ApiKeyCreateIn, request: Request, p: Principal = Depends(can_manage), db: Session = Depends(get_db)):
    """Needs the token of an administrator; an API key cannot create keys. The full key is in this response only."""
    k, raw = api_keys.create(db, p.user, body.name, body.role, body.expires_in_days, body.rate_limit_per_min, client_ip(request))
    return Item(data=ApiKeyCreatedOut(**_out(k), api_key=raw))


@router.get("/api-keys", response_model=Page[ApiKeyOut], responses=errors(), summary="List API keys")
def list_keys(paging: Paging = Depends(), p: Principal = Depends(can_list), db: Session = Depends(get_db),
              state: Literal["active", "inactive"] | None = Query(None, description="`inactive`: revoked or expired")):
    """Newest first. The secret part of a key is never returned."""
    stmt = select(ApiKey).where(ApiKey.organization_id == p.organization_id).order_by(ApiKey.created_at.desc(), ApiKey.id)
    if state:
        dead = ApiKey.revoked_at.is_not(None) | (ApiKey.expires_at.is_not(None) & (ApiKey.expires_at <= api_keys.now()))
        stmt = stmt.where(dead if state == "inactive" else ~dead)
    rows, total = paginate(db, stmt, paging)
    return Page(data=[ApiKeyOut(**_out(k)) for (k,) in rows], pagination=paging.meta(total))


@router.get("/api-keys/{key_id}", response_model=Item[ApiKeyOut], responses=errors(404), summary="Get an API key")
def get_key(key_id: uuid.UUID, p: Principal = Depends(can_list), db: Session = Depends(get_db)):
    return Item(data=ApiKeyOut(**_out(api_keys.get(db, p.organization_id, key_id))))


@router.delete("/api-keys/{key_id}", response_model=Item[ApiKeyOut], responses=errors(404), summary="Revoke an API key")
def revoke_key(key_id: uuid.UUID, request: Request, p: Principal = Depends(can_manage), db: Session = Depends(get_db)):
    """Takes effect at once: the next request is refused and open WebSocket streams of the key are closed. Cannot be undone."""
    return Item(data=ApiKeyOut(**_out(api_keys.revoke(db, p.user, key_id, client_ip(request)))))


@router.post("/api-keys/{key_id}/rotate", status_code=201, response_model=Item[ApiKeyCreatedOut], responses=errors(404, 409), summary="Rotate an API key")
def rotate_key(key_id: uuid.UUID, request: Request, body: RotateIn | None = None, p: Principal = Depends(can_manage), db: Session = Depends(get_db)):
    """Issues a replacement with the same name, role, limit and lifetime. With `overlap_hours` the old key keeps working that long,
    so that clients can be switched over without an interruption."""
    new, raw, _old = api_keys.rotate(db, p.user, key_id, body.overlap_hours if body else 0, client_ip(request))
    return Item(data=ApiKeyCreatedOut(**_out(new), api_key=raw))
