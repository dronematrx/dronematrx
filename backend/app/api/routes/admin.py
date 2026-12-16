"""Settings › Organization, Users & Roles, Audit log (Sprint 9.2 A, B, F)."""
from __future__ import annotations

import csv
import io
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import String, cast, func, or_, select
from sqlalchemy.orm import Session

from app.api.deps import RequirePermission
from app.db.session import get_db
from app.models.audit_log import AuditLog
from app.models.organization import Organization
from app.models.sprint9_10 import UserInvitation
from app.models.user import User
from app.repositories.audit_repository import AuditRepository
from app.services import user_admin

router = APIRouter(tags=["admin"])

can_view_org = RequirePermission("organization.view")
can_manage_org = RequirePermission("organization.manage")
can_view_users = RequirePermission("users.view")
can_manage_users = RequirePermission("users.manage")
can_view_audit = RequirePermission("audit.view")
can_export_audit = RequirePermission("audit.export")

AUDIT_EXPORT_MAX = 50_000


def _ip(request: Request) -> str | None:
    return request.client.host if request.client else None


# ------------------------------------------------------------------ organization

class OrganizationIn(BaseModel):
    name: str | None = Field(default=None, max_length=255)
    description: str | None = Field(default=None, max_length=2000)
    contact_email: str | None = Field(default=None, max_length=255)
    contact_phone: str | None = Field(default=None, max_length=40)
    address: str | None = Field(default=None, max_length=2000)
    website: str | None = Field(default=None, max_length=255)
    timezone: str | None = Field(default=None, max_length=64)
    preferences: dict | None = None
    operational_defaults: dict | None = None


@router.get("/organization")
def get_organization(db: Session = Depends(get_db), user: User = Depends(can_view_org)) -> dict:
    return user_admin.organization_view(db.get(Organization, user.organization_id))


@router.patch("/organization")
def patch_organization(payload: OrganizationIn, request: Request, db: Session = Depends(get_db), user: User = Depends(can_manage_org)) -> dict:
    org = db.get(Organization, user.organization_id)
    org = user_admin.update_organization(db, org, user, payload.model_dump(exclude_unset=True), _ip(request))
    return user_admin.organization_view(org)


@router.put("/organization/logo", status_code=204, response_class=Response, response_model=None)
async def put_logo(request: Request, file: UploadFile = File(...), db: Session = Depends(get_db), user: User = Depends(can_manage_org)) -> None:
    data = await file.read(user_admin.LOGO_MAX_BYTES + 1)
    user_admin.set_logo(db, db.get(Organization, user.organization_id), user, data, file.content_type or "", _ip(request))


@router.get("/organization/logo")
def get_logo(db: Session = Depends(get_db), user: User = Depends(can_view_org)) -> Response:
    org = db.get(Organization, user.organization_id)
    if not org.logo_type:
        raise HTTPException(404, "No logo")
    return Response(org.logo_data, media_type=org.logo_type,
                    headers={"Cache-Control": "private, max-age=300", "X-Content-Type-Options": "nosniff",
                             "Content-Security-Policy": "default-src 'none'"})


# ------------------------------------------------------------------ users

class UserCreateIn(BaseModel):
    email: str = Field(max_length=255)
    full_name: str = Field(max_length=255)
    role: str
    password: str = Field(max_length=128)


class UserPatchIn(BaseModel):
    full_name: str | None = Field(default=None, max_length=255)
    role: str | None = None
    active: bool | None = None
    password: str | None = Field(default=None, max_length=128)


class InviteIn(BaseModel):
    email: str = Field(max_length=255)
    full_name: str = Field(default="", max_length=255)
    role: str


@router.get("/users")
def list_users(include_inactive: bool = True, db: Session = Depends(get_db), user: User = Depends(can_view_users)) -> dict:
    q = select(User).where(User.organization_id == user.organization_id).order_by(User.created_at)
    if not include_inactive:
        q = q.where(User.active.is_(True))
    users = db.execute(q).scalars().all()
    invites = db.execute(select(UserInvitation).where(UserInvitation.organization_id == user.organization_id)
                         .order_by(UserInvitation.created_at.desc()).limit(100)).scalars().all()
    return {"users": [user_admin.user_view(u) for u in users], "invitations": [user_admin.invitation_view(i) for i in invites],
            "roles": ["ADMIN", "OPERATOR", "ANALYST", "OBSERVER"], "me": str(user.id)}


@router.post("/users", status_code=201)
def create_user(payload: UserCreateIn, request: Request, db: Session = Depends(get_db), user: User = Depends(can_manage_users)) -> dict:
    return user_admin.user_view(user_admin.create_user(db, user, payload.email, payload.full_name, payload.role, payload.password, _ip(request)))


@router.patch("/users/{user_id}")
def patch_user(user_id: uuid.UUID, payload: UserPatchIn, request: Request, db: Session = Depends(get_db), user: User = Depends(can_manage_users)) -> dict:
    target = user_admin.get_org_user(db, user, user_id)
    return user_admin.user_view(user_admin.update_user(db, user, target, payload.model_dump(exclude_unset=True), _ip(request)))


@router.delete("/users/{user_id}", status_code=204, response_class=Response, response_model=None)
def delete_user(user_id: uuid.UUID, request: Request, confirm: str = Query(..., description="must equal the user's e-mail"),
                db: Session = Depends(get_db), user: User = Depends(can_manage_users)) -> None:
    target = user_admin.get_org_user(db, user, user_id)
    if confirm.strip().lower() != target.email:
        raise HTTPException(400, "Type the user's e-mail to confirm deletion")
    user_admin.delete_user(db, user, target, _ip(request))


@router.get("/users/{user_id}/activity")
def user_activity(user_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(can_view_users)) -> dict:
    target = user_admin.get_org_user(db, user, user_id)
    return {"user": user_admin.user_view(target), "activity": user_admin.user_activity(db, user, target)}


@router.post("/users/invitations", status_code=201)
def invite(payload: InviteIn, request: Request, db: Session = Depends(get_db), user: User = Depends(can_manage_users)) -> dict:
    inv, token = user_admin.create_invitation(db, user, payload.email, payload.full_name, payload.role, _ip(request))
    # The token is returned exactly once (only its hash is stored). No e-mail service is
    # configured, so the administrator passes the link on.
    return {**user_admin.invitation_view(inv), "token": token, "accept_path": f"/accept-invite?token={token}"}


@router.delete("/users/invitations/{inv_id}", status_code=204, response_class=Response, response_model=None)
def revoke_invite(inv_id: uuid.UUID, request: Request, db: Session = Depends(get_db), user: User = Depends(can_manage_users)) -> None:
    user_admin.revoke_invitation(db, user, inv_id, _ip(request))
    db.commit()


# ------------------------------------------------------------------ audit log (read-only)

def _audit_query(user: User, start: datetime | None, end: datetime | None, user_id: uuid.UUID | None, action: str | None,
                 resource: str | None, outcome: str | None, q: str | None):
    stmt = select(AuditLog).where(AuditLog.organization_id == user.organization_id)
    if start:
        stmt = stmt.where(AuditLog.timestamp >= start)
    if end:
        stmt = stmt.where(AuditLog.timestamp <= end)
    if user_id:
        stmt = stmt.where(AuditLog.user_id == user_id)
    if action:
        stmt = stmt.where(AuditLog.action == action)
    if resource:
        stmt = stmt.where(AuditLog.resource == resource)
    if outcome:
        stmt = stmt.where(AuditLog.outcome == outcome)
    if q:
        like = f"%{q.strip()[:100]}%"  # bound parameter: no SQL injection; length-capped
        stmt = stmt.where(or_(AuditLog.action.ilike(like), AuditLog.resource.ilike(like), AuditLog.resource_id.ilike(like),
                              AuditLog.user_email.ilike(like), cast(AuditLog.event_metadata, String).ilike(like)))
    return stmt


def _audit_row(r: AuditLog) -> dict:
    return {"id": str(r.id), "timestamp": r.timestamp.isoformat() if r.timestamp else None, "user_id": str(r.user_id) if r.user_id else None,
            "user_email": r.user_email, "organization_id": str(r.organization_id) if r.organization_id else None, "action": r.action,
            "resource": r.resource, "resource_id": r.resource_id, "outcome": r.outcome, "ip_address": r.ip_address,
            "metadata": r.event_metadata or {}}


@router.get("/audit-logs")
def list_audit_logs(start: datetime | None = None, end: datetime | None = None, user_id: uuid.UUID | None = None, action: str | None = None,
                    resource: str | None = None, outcome: str | None = None, q: str | None = None,
                    page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200),
                    db: Session = Depends(get_db), user: User = Depends(can_view_audit)) -> dict:
    stmt = _audit_query(user, start, end, user_id, action, resource, outcome, q)
    total = db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()
    rows = db.execute(stmt.order_by(AuditLog.timestamp.desc(), AuditLog.id).offset((page - 1) * page_size).limit(page_size)).scalars().all()
    facets = {
        "actions": sorted(a for (a,) in db.execute(select(AuditLog.action).where(AuditLog.organization_id == user.organization_id).distinct())),
        "resources": sorted(r for (r,) in db.execute(select(AuditLog.resource).where(AuditLog.organization_id == user.organization_id).distinct())),
        "outcomes": ["success", "denied", "failure"],
    }
    return {"items": [_audit_row(r) for r in rows], "total": total, "page": page, "page_size": page_size, "facets": facets}


@router.get("/audit-logs/export.csv")
def export_audit_logs(request: Request, start: datetime | None = None, end: datetime | None = None, user_id: uuid.UUID | None = None,
                      action: str | None = None, resource: str | None = None, outcome: str | None = None, q: str | None = None,
                      db: Session = Depends(get_db), user: User = Depends(can_export_audit)) -> StreamingResponse:
    stmt = _audit_query(user, start, end, user_id, action, resource, outcome, q).order_by(AuditLog.timestamp.desc()).limit(AUDIT_EXPORT_MAX)
    rows = db.execute(stmt).scalars().all()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["event_id", "timestamp_utc", "user_id", "user_email", "organization_id", "action", "resource", "resource_id",
                "outcome", "ip_address", "metadata_json"])
    import json
    for r in rows:
        w.writerow([_csv_safe(v) for v in (r.id, r.timestamp.isoformat() if r.timestamp else "", r.user_id or "", r.user_email or "",
                                           r.organization_id or "", r.action, r.resource, r.resource_id or "", r.outcome, r.ip_address or "",
                                           json.dumps(r.event_metadata or {}, default=str, sort_keys=True))])
    AuditRepository(db).record(user.id, "audit_log_exported", "audit_log", None, _ip(request),
                               {"rows": len(rows), "filters": {k: str(v) for k, v in dict(start=start, end=end, user_id=user_id, action=action,
                                                                                     resource=resource, outcome=outcome, q=q).items() if v}})
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": 'attachment; filename="audit_log.csv"'})


def _csv_safe(v) -> str:
    """Neutralise spreadsheet formula injection (=, +, -, @ at the start of a cell)."""
    s = "" if v is None else str(v)
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s
