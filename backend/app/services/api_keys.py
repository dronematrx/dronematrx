"""API keys of the public API (Sprint 11).

    dmx_<prefix>_<secret>      e.g. dmx_3f9a1c20_...

* ``prefix`` (8 hex characters) is public: it identifies the key in lists and logs.
* ``secret`` is 256 random bits. Only the SHA-256 digest of the whole key is
  stored. A slow password hash is not needed: the input is random, not guessable.
* A key belongs to an organization and acts for its owner. It holds at most the
  *current* role of that owner, and stops working when the owner is deactivated.
* Rotation issues a new key and either revokes the old one or lets it live for a
  short overlap. The old secret is never shown again, because it is not stored.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import event, func, or_, select, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.audit_log import AuditLog
from app.models.sprint11 import API_KEY_ROLES, ApiKey
from app.models.user import User
from app.repositories.audit_repository import AuditRepository

KEY_PREFIX = "dmx_"
ROLE_RANK = {"OBSERVER": 0, "ANALYST": 1, "OPERATOR": 2, "ADMIN": 3}


class ApiKeyError(Exception):
    def __init__(self, code: str, message: str, status: int = 401):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


def now() -> datetime:
    return datetime.now(timezone.utc)


def digest(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def state(k: ApiKey) -> str:
    if k.revoked_at is not None:
        return "revoked"
    if k.expires_at is not None and k.expires_at <= now():
        return "expired"
    if k.owner is None or not k.owner.active:
        return "owner_inactive"
    return "active"


def effective_role(k: ApiKey) -> str:
    """The key's role, capped by what its owner may do today."""
    return min(k.role, k.owner.role, key=lambda r: ROLE_RANK[r])


def authenticate(db: Session, raw: str) -> ApiKey:
    """The key behind ``raw``, or ApiKeyError. The message does not tell a caller
    without the secret whether the prefix exists."""
    parts = raw.split("_", 2)
    k = db.execute(select(ApiKey).where(ApiKey.prefix == parts[1])).scalar_one_or_none() if len(parts) == 3 and parts[0] == "dmx" else None
    if not hmac.compare_digest(digest(raw), k.key_hash if k else "0" * 64) or k is None:
        raise ApiKeyError("INVALID_API_KEY", "Invalid API key")
    st = state(k)
    if st != "active":
        raise ApiKeyError({"revoked": "API_KEY_REVOKED", "expired": "API_KEY_EXPIRED"}.get(st, "API_KEY_OWNER_INACTIVE"),
                          {"revoked": "This API key has been revoked", "expired": "This API key has expired"}.get(
                              st, "The owner of this API key is no longer active"))
    return k


def touch(db: Session, k: ApiKey, ip: str | None) -> None:
    """Usage tracking, as one atomic UPDATE."""
    db.execute(update(ApiKey).where(ApiKey.id == k.id).values(request_count=ApiKey.request_count + 1, last_used_at=now(), last_used_ip=ip)
               .execution_options(synchronize_session=False))
    db.commit()


def _new(db: Session, org_id: uuid.UUID, owner: User, name: str, role: str, expires_at: datetime | None, rate: int | None,
         rotated_from: ApiKey | None = None) -> tuple[ApiKey, str]:
    prefix = secrets.token_hex(4)
    raw = f"{KEY_PREFIX}{prefix}_{secrets.token_urlsafe(32)}"
    k = ApiKey(organization_id=org_id, owner_id=owner.id, name=name, prefix=prefix, key_hash=digest(raw), role=role, expires_at=expires_at,
               rate_limit_per_min=rate, rotated_from_id=rotated_from.id if rotated_from else None)
    db.add(k)
    db.flush()
    return k, raw


def active_count(db: Session, org_id: uuid.UUID) -> int:
    return db.execute(select(func.count()).select_from(ApiKey).where(
        ApiKey.organization_id == org_id, ApiKey.revoked_at.is_(None),
        or_(ApiKey.expires_at.is_(None), ApiKey.expires_at > now()))).scalar_one()


def create(db: Session, actor: User, name: str, role: str, expires_in_days: int | None, rate_limit_per_min: int | None,
           ip: str | None) -> tuple[ApiKey, str]:
    if role not in API_KEY_ROLES:
        raise ApiKeyError("INVALID_ROLE", f"role must be one of {', '.join(API_KEY_ROLES)}", 422)
    s = get_settings()
    if active_count(db, actor.organization_id) >= s.API_KEY_MAX_PER_ORG:
        raise ApiKeyError("API_KEY_LIMIT", f"An organization can have at most {s.API_KEY_MAX_PER_ORG} active API keys", 409)
    expires_at = now() + timedelta(days=expires_in_days) if expires_in_days else None
    k, raw = _new(db, actor.organization_id, actor, name.strip(), role, expires_at, rate_limit_per_min)
    AuditRepository(db).record(actor.id, "api_key_created", "api_key", str(k.id), ip,
                               {"name": k.name, "prefix": k.prefix, "role": role, "expires_at": expires_at.isoformat() if expires_at else None})
    return k, raw


def get(db: Session, org_id: uuid.UUID, key_id: uuid.UUID) -> ApiKey:
    k = db.get(ApiKey, key_id)
    if k is None or k.organization_id != org_id:
        raise ApiKeyError("API_KEY_NOT_FOUND", "API key not found", 404)
    return k


def _close_sockets(key_id: uuid.UUID) -> None:
    from app.websocket.public_stream import hub
    hub.close_soon(key_id=str(key_id))


def revoke(db: Session, actor: User, key_id: uuid.UUID, ip: str | None) -> ApiKey:
    k = get(db, actor.organization_id, key_id)
    if k.revoked_at is None:
        k.revoked_at, k.revoked_by = now(), actor.id
        AuditRepository(db).record(actor.id, "api_key_revoked", "api_key", str(k.id), ip, {"name": k.name, "prefix": k.prefix})
        _close_sockets(k.id)
    return k


def rotate(db: Session, actor: User, key_id: uuid.UUID, overlap_hours: int, ip: str | None) -> tuple[ApiKey, str, ApiKey]:
    """Returns (new key, its secret, the old key)."""
    old = get(db, actor.organization_id, key_id)
    if state(old) in ("revoked", "expired"):
        raise ApiKeyError("API_KEY_INACTIVE", f"This API key is {state(old)}; create a new one instead", 409)
    # Same lifetime as before, starting now.
    lifetime = old.expires_at - old.created_at if old.expires_at else None
    new, raw = _new(db, old.organization_id, actor, old.name, old.role, now() + lifetime if lifetime else None, old.rate_limit_per_min, old)
    if overlap_hours:
        end = now() + timedelta(hours=overlap_hours)
        old.expires_at = min(old.expires_at, end) if old.expires_at else end
    else:
        old.revoked_at, old.revoked_by = now(), actor.id
    AuditRepository(db).record(actor.id, "api_key_rotated", "api_key", str(old.id), ip,
                               {"name": old.name, "prefix": old.prefix, "new_key_id": str(new.id), "new_prefix": new.prefix,
                                "overlap_hours": overlap_hours})
    if not overlap_hours:
        _close_sockets(old.id)
    return new, raw, old


# ------------------------------------------------------------------ audit

AUDIT_INFO_KEY = "dmx_api_key"


def mark_session(db: Session, k: ApiKey | None) -> None:
    """Audit entries written through this session name the API key that caused them."""
    if k is None:
        db.info.pop(AUDIT_INFO_KEY, None)
    else:
        db.info[AUDIT_INFO_KEY] = {"api_key_id": str(k.id), "api_key_prefix": k.prefix, "api_key_name": k.name}


@event.listens_for(Session, "before_flush")
def _stamp_audit(session: Session, _ctx, _instances) -> None:
    info = session.info.get(AUDIT_INFO_KEY)
    if info:
        for obj in session.new:
            if isinstance(obj, AuditLog):
                obj.event_metadata = {**(obj.event_metadata or {}), **info}
