"""Users & roles and organization settings (Sprint 9.2 A/B).

Rules enforced here (not only in the UI):
* an organization always keeps at least one active ADMIN;
* nobody changes their own role, deactivates or deletes themselves;
* a role change, deactivation or password reset revokes the user's tokens;
* invitation tokens are random, shown once, stored only as a SHA-256 hash,
  single-use and expiring;
* every change is audited with before/after values (never passwords).
"""
from __future__ import annotations

import hashlib
import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.models.audit_log import AuditLog
from app.models.organization import Organization
from app.models.sprint9_10 import UserInvitation
from app.models.user import VALID_ROLES, User
from app.repositories.audit_repository import AuditRepository

INVITE_TTL = timedelta(days=7)
MIN_PASSWORD = 10
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE_RE = re.compile(r"^\+?[0-9 ()\-]{6,30}$")
URL_RE = re.compile(r"^https?://[^\s<>\"']{3,250}$")
LOGO_TYPES = {"image/png": b"\x89PNG\r\n\x1a\n", "image/jpeg": b"\xff\xd8\xff", "image/webp": b"RIFF"}  # no SVG: script risk
LOGO_MAX_BYTES = 512 * 1024

PREFERENCE_RULES = {
    "units": ("choice", ("metric", "imperial")),
    "date_format": ("choice", ("YYYY-MM-DD", "DD/MM/YYYY", "MM/DD/YYYY")),
    "map_style": ("choice", ("streets", "satellite_if_licensed")),
    "telemetry_refresh_hz": ("number", (1, 10)),
}
DEFAULT_RULES = {
    "default_altitude_m": ("number", (5, 120)),
    "default_speed_mps": ("number", (1, 20)),
    "default_overlap_pct": ("number", (10, 90)),
    "low_battery_warning_pct": ("number", (10, 60)),
    "require_preflight_checklist": ("bool", None),
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _bad(msg: str, code: int = 422) -> HTTPException:
    return HTTPException(status_code=code, detail=msg)


def _validate_map(values: dict, rules: dict, what: str) -> dict:
    out = {}
    for k, v in values.items():
        if k not in rules:
            raise _bad(f"Unknown {what} '{k}'")
        kind, arg = rules[k]
        if kind == "choice" and v not in arg:
            raise _bad(f"{what} '{k}' must be one of {', '.join(arg)}")
        if kind == "number":
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not (arg[0] <= v <= arg[1]):
                raise _bad(f"{what} '{k}' must be a number between {arg[0]} and {arg[1]}")
        if kind == "bool" and not isinstance(v, bool):
            raise _bad(f"{what} '{k}' must be true or false")
        out[k] = v
    return out


# ------------------------------------------------------------------ organization

def organization_view(org: Organization) -> dict:
    return {
        "id": str(org.id), "name": org.name, "slug": org.slug, "description": org.description,
        "contact_email": org.contact_email, "contact_phone": org.contact_phone, "address": org.address,
        "website": org.website, "timezone": org.timezone or "UTC", "preferences": org.preferences or {},
        "operational_defaults": org.operational_defaults or {}, "has_logo": org.logo_type is not None,
        "subscription_tier": org.subscription_tier,
        "updated_at": org.updated_at.isoformat() if org.updated_at else None,
        "preference_options": {k: list(v[1]) if v[0] == "choice" else v[1] for k, v in PREFERENCE_RULES.items()},
        "default_ranges": {k: v[1] for k, v in DEFAULT_RULES.items()},
    }


def update_organization(db: Session, org: Organization, actor: User, changes: dict, ip: str | None) -> Organization:
    before, after = {}, {}
    for field in ("name", "description", "contact_email", "contact_phone", "address", "website", "timezone"):
        if field not in changes:
            continue
        v = changes[field]
        if isinstance(v, str):
            v = v.strip() or None
        if field == "name" and not v:
            raise _bad("Organization name is required")
        if field == "name" and len(v) > 255:
            raise _bad("Organization name is too long")
        if field == "contact_email" and v and not EMAIL_RE.match(v):
            raise _bad("Contact e-mail is not valid")
        if field == "contact_phone" and v and not PHONE_RE.match(v):
            raise _bad("Contact phone is not valid")
        if field == "website" and v and not URL_RE.match(v):
            raise _bad("Website must be an http(s) URL")
        if field == "timezone":
            v = v or "UTC"
            # PostgreSQL is the time-zone authority (it does the analytics bucketing too)
            if db.execute(text("SELECT 1 FROM pg_timezone_names WHERE name = :n"), {"n": v}).first() is None:
                raise _bad(f"Unknown time zone '{v}'")
        if field in ("description", "address") and v and len(v) > 2000:
            raise _bad(f"{field} is too long")
        if getattr(org, field) != v:
            before[field], after[field] = getattr(org, field), v
            setattr(org, field, v)
    if "preferences" in changes:
        prefs = {**(org.preferences or {}), **_validate_map(changes["preferences"] or {}, PREFERENCE_RULES, "preference")}
        if prefs != (org.preferences or {}):
            before["preferences"], after["preferences"] = org.preferences, prefs
            org.preferences = prefs
    if "operational_defaults" in changes:
        d = {**(org.operational_defaults or {}), **_validate_map(changes["operational_defaults"] or {}, DEFAULT_RULES, "default")}
        if d != (org.operational_defaults or {}):
            before["operational_defaults"], after["operational_defaults"] = org.operational_defaults, d
            org.operational_defaults = d
    if not after:
        return org
    db.add(org)
    AuditRepository(db).record(actor.id, "organization_updated", "organization", str(org.id), ip, {"before": before, "after": after})
    db.refresh(org)
    return org


def set_logo(db: Session, org: Organization, actor: User, data: bytes, content_type: str, ip: str | None) -> None:
    if content_type not in LOGO_TYPES:
        raise _bad("Logo must be PNG, JPEG or WebP (SVG is not accepted)")
    if len(data) > LOGO_MAX_BYTES:
        raise _bad(f"Logo must be at most {LOGO_MAX_BYTES // 1024} KB", 413)
    if not data.startswith(LOGO_TYPES[content_type]) or (content_type == "image/webp" and data[8:12] != b"WEBP"):
        raise _bad("File content does not match its image type")
    org.logo_data, org.logo_type = data, content_type
    db.add(org)
    AuditRepository(db).record(actor.id, "organization_logo_updated", "organization", str(org.id), ip,
                               {"bytes": len(data), "type": content_type, "sha256": hashlib.sha256(data).hexdigest()})


# ------------------------------------------------------------------ users

def user_view(u: User) -> dict:
    return {"id": str(u.id), "email": u.email, "full_name": u.full_name, "role": u.role, "active": u.active,
            "last_login": u.last_login.isoformat() if u.last_login else None,
            "created_at": u.created_at.isoformat() if u.created_at else None,
            "deactivated_at": u.deactivated_at.isoformat() if u.deactivated_at else None}


def get_org_user(db: Session, actor: User, user_id: uuid.UUID) -> User:
    u = db.get(User, user_id)
    if u is None or u.organization_id != actor.organization_id:
        raise _bad("User not found", 404)  # same answer for other orgs: no existence oracle
    return u


def _active_admins(db: Session, org_id: uuid.UUID, excluding: uuid.UUID | None = None) -> int:
    q = select(func.count()).select_from(User).where(User.organization_id == org_id, User.role == "ADMIN", User.active.is_(True))
    if excluding is not None:
        q = q.where(User.id != excluding)
    return db.execute(q).scalar_one()


def _check_password(pw: str) -> None:
    if len(pw) < MIN_PASSWORD:
        raise _bad(f"Password must be at least {MIN_PASSWORD} characters")
    if pw.isalpha() or pw.isdigit():
        raise _bad("Password must mix letters with digits or symbols")


def create_user(db: Session, actor: User, email: str, full_name: str, role: str, password: str, ip: str | None) -> User:
    email = email.strip().lower()
    if not EMAIL_RE.match(email):
        raise _bad("E-mail is not valid")
    if role not in VALID_ROLES:
        raise _bad("Unknown role")
    if not full_name.strip():
        raise _bad("Name is required")
    _check_password(password)
    if db.execute(select(User).where(User.email == email)).scalar_one_or_none() is not None:
        raise _bad("A user with this e-mail already exists", 409)
    u = User(organization_id=actor.organization_id, email=email, full_name=full_name.strip(), role=role,
             password_hash=hash_password(password), active=True)
    db.add(u)
    db.flush()
    AuditRepository(db).record(actor.id, "user_created", "user", str(u.id), ip, {"email": email, "role": role})
    db.refresh(u)
    return u


def update_user(db: Session, actor: User, target: User, changes: dict, ip: str | None) -> User:
    before, after = {}, {}
    revoke = False
    if "full_name" in changes and changes["full_name"] is not None:
        name = changes["full_name"].strip()
        if not name:
            raise _bad("Name is required")
        if name != target.full_name:
            before["full_name"], after["full_name"] = target.full_name, name
            target.full_name = name
    if "role" in changes and changes["role"] is not None and changes["role"] != target.role:
        role = changes["role"]
        if role not in VALID_ROLES:
            raise _bad("Unknown role")
        if target.id == actor.id:
            raise _bad("You cannot change your own role", 403)
        if target.role == "ADMIN" and target.active and _active_admins(db, target.organization_id, excluding=target.id) == 0:
            raise _bad("This is the last active administrator; promote someone else first", 409)
        before["role"], after["role"] = target.role, role
        target.role = role
        revoke = True
    if "active" in changes and changes["active"] is not None and changes["active"] != target.active:
        if target.id == actor.id:
            raise _bad("You cannot deactivate yourself", 403)
        if not changes["active"] and target.role == "ADMIN" and _active_admins(db, target.organization_id, excluding=target.id) == 0:
            raise _bad("This is the last active administrator", 409)
        before["active"], after["active"] = target.active, changes["active"]
        target.active = changes["active"]
        target.deactivated_at = None if target.active else _now()
        revoke = True
    if "password" in changes and changes["password"]:
        _check_password(changes["password"])
        target.password_hash = hash_password(changes["password"])
        after["password"] = "reset"
        revoke = True
    if not after:
        return target
    if revoke:
        target.token_version = (target.token_version or 0) + 1
    db.add(target)
    action = "user_role_changed" if "role" in after else "user_deactivated" if after.get("active") is False else \
        "user_reactivated" if after.get("active") is True else "user_updated"
    AuditRepository(db).record(actor.id, action, "user", str(target.id), ip, {"email": target.email, "before": before, "after": after})
    db.refresh(target)
    if revoke:  # committed by the audit record above
        from app.services.notifications import dispatcher
        dispatcher.revoke_user(str(target.id))
    return target


def delete_user(db: Session, actor: User, target: User, ip: str | None) -> None:
    if target.id == actor.id:
        raise _bad("You cannot delete yourself", 403)
    if target.role == "ADMIN" and target.active and _active_admins(db, target.organization_id, excluding=target.id) == 0:
        raise _bad("This is the last active administrator", 409)
    snapshot = {"email": target.email, "role": target.role, "full_name": target.full_name}
    tid = str(target.id)
    try:
        db.delete(target)
        db.flush()
    except IntegrityError:
        db.rollback()
        raise _bad("This user is referenced by records that must be kept; deactivate the account instead", 409)
    AuditRepository(db).record(actor.id, "user_deleted", "user", tid, ip, snapshot)
    from app.services.notifications import dispatcher
    dispatcher.revoke_user(tid)


def user_activity(db: Session, actor: User, target: User, limit: int = 50) -> list[dict]:
    rows = db.execute(select(AuditLog).where(AuditLog.user_id == target.id, AuditLog.organization_id == actor.organization_id)
                      .order_by(AuditLog.timestamp.desc()).limit(limit)).scalars().all()
    return [{"id": str(r.id), "action": r.action, "resource": r.resource, "resource_id": r.resource_id, "outcome": r.outcome,
             "timestamp": r.timestamp.isoformat()} for r in rows]


# ------------------------------------------------------------------ invitations

def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def invitation_view(i: UserInvitation) -> dict:
    state = "accepted" if i.accepted_at else "revoked" if i.revoked_at else "expired" if i.expires_at < _now() else "pending"
    return {"id": str(i.id), "email": i.email, "full_name": i.full_name, "role": i.role, "state": state,
            "expires_at": i.expires_at.isoformat(), "created_at": i.created_at.isoformat() if i.created_at else None}


def create_invitation(db: Session, actor: User, email: str, full_name: str, role: str, ip: str | None) -> tuple[UserInvitation, str]:
    email = email.strip().lower()
    if not EMAIL_RE.match(email):
        raise _bad("E-mail is not valid")
    if role not in VALID_ROLES:
        raise _bad("Unknown role")
    if db.execute(select(User).where(User.email == email)).scalar_one_or_none() is not None:
        raise _bad("A user with this e-mail already exists", 409)
    pending = db.execute(select(UserInvitation).where(UserInvitation.organization_id == actor.organization_id, UserInvitation.email == email,
                                                      UserInvitation.accepted_at.is_(None), UserInvitation.revoked_at.is_(None),
                                                      UserInvitation.expires_at > _now())).scalars().all()
    for p in pending:  # one live invitation per address
        p.revoked_at = _now()
    token = secrets.token_urlsafe(32)
    inv = UserInvitation(organization_id=actor.organization_id, email=email, full_name=full_name.strip(), role=role,
                         token_hash=_hash(token), invited_by=actor.id, expires_at=_now() + INVITE_TTL)
    db.add(inv)
    db.flush()
    AuditRepository(db).record(actor.id, "user_invited", "user_invitation", str(inv.id), ip, {"email": email, "role": role})
    db.refresh(inv)
    return inv, token


def revoke_invitation(db: Session, actor: User, inv_id: uuid.UUID, ip: str | None) -> None:
    inv = db.get(UserInvitation, inv_id)
    if inv is None or inv.organization_id != actor.organization_id:
        raise _bad("Invitation not found", 404)
    if inv.accepted_at is None and inv.revoked_at is None:
        inv.revoked_at = _now()
        AuditRepository(db).record(actor.id, "user_invitation_revoked", "user_invitation", str(inv.id), ip, {"email": inv.email})


def accept_invitation(db: Session, token: str, password: str, full_name: str | None, ip: str | None) -> User:
    inv = db.execute(select(UserInvitation).where(UserInvitation.token_hash == _hash(token)).with_for_update()).scalar_one_or_none()
    if inv is None or inv.accepted_at or inv.revoked_at or inv.expires_at < _now():
        AuditRepository(db).record(None, "invitation_accept_failed", "user_invitation", None, ip, {}, outcome="failure",
                                   organization_id=inv.organization_id if inv else None)
        raise _bad("Invitation is invalid or has expired", 400)
    _check_password(password)
    if db.execute(select(User).where(User.email == inv.email)).scalar_one_or_none() is not None:
        raise _bad("A user with this e-mail already exists", 409)
    u = User(organization_id=inv.organization_id, email=inv.email, full_name=(full_name or inv.full_name or inv.email).strip(),
             role=inv.role, password_hash=hash_password(password), active=True)
    db.add(u)
    inv.accepted_at = _now()
    db.flush()
    AuditRepository(db).record(u.id, "user_invitation_accepted", "user", str(u.id), ip, {"email": u.email, "role": u.role})
    db.refresh(u)
    return u
