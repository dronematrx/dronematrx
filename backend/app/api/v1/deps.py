"""Authentication, permissions and rate limits of the public API.

Two credentials, one permission matrix (app/core/permissions.py):

* ``X-API-Key: dmx_...`` (or ``Authorization: Bearer dmx_...``): external applications;
* ``Authorization: Bearer <JWT>``: a signed-in user, the same token the web app uses.
"""
import math
import uuid
from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request
from fastapi.security import APIKeyHeader, HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.api.deps import SAFE_METHODS, get_current_user
from app.api.v1.errors import PublicError
from app.core import rate_limit
from app.core.config import get_settings
from app.core.permissions import has_permission, roles_with
from app.db.session import get_db
from app.models.sprint11 import ApiKey
from app.models.user import User
from app.repositories.audit_repository import AuditRepository
from app.services import api_keys

api_key_scheme = APIKeyHeader(name="X-API-Key", scheme_name="ApiKey", auto_error=False,
                              description="API key created by an administrator (Settings > API Keys).")
bearer_scheme = HTTPBearer(scheme_name="UserToken", auto_error=False, description="Access token of a signed-in user (POST /auth/login).")
CHALLENGE = {"WWW-Authenticate": "Bearer"}


@dataclass(frozen=True)
class Principal:
    user: User  # the signed-in user, or the owner a key acts for
    role: str  # effective role: for a key, never more than its own role or its owner's
    api_key: ApiKey | None = None

    @property
    def organization_id(self) -> uuid.UUID:
        return self.user.organization_id

    @property
    def credential(self) -> str:
        return f"key:{self.api_key.id}" if self.api_key else f"user:{self.user.id}"


def client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def _too_many(message: str, retry_s: float) -> PublicError:
    return PublicError(429, "RATE_LIMITED", message, headers={"Retry-After": str(max(1, math.ceil(retry_s)))})


def resolve(db: Session, ip: str | None, api_key: str | None, bearer: str | None) -> Principal:
    """Credential -> Principal (shared by REST and the WebSocket). Refused credentials are counted per address."""
    failures, ip_key = rate_limit.api_auth_failures_by_ip, ip or "unknown"
    failures.limit = get_settings().PUBLIC_API_AUTH_FAILURES_PER_MIN
    wait = failures.blocked(ip_key)
    if wait:
        raise _too_many("Too many refused credentials from this address", wait)
    raw = api_key or (bearer if bearer and bearer.startswith(api_keys.KEY_PREFIX) else None)
    try:
        if raw:
            k = api_keys.authenticate(db, raw.strip())
            return Principal(k.owner, api_keys.effective_role(k), k)
        if bearer:
            user = get_current_user(HTTPAuthorizationCredentials(scheme="Bearer", credentials=bearer), db)
            return Principal(user, user.role)
    except api_keys.ApiKeyError as exc:
        failures.hit(ip_key)
        raise PublicError(exc.status, exc.code, exc.message, headers=CHALLENGE) from exc
    except HTTPException as exc:
        failures.hit(ip_key)
        raise PublicError(401, "INVALID_TOKEN", str(exc.detail), headers=CHALLENGE) from exc
    raise PublicError(401, "UNAUTHENTICATED", "Send an API key in X-API-Key, or a user token in Authorization: Bearer", headers=CHALLENGE)


def authenticate(request: Request, db: Session = Depends(get_db), api_key: str | None = Depends(api_key_scheme),
                 bearer: HTTPAuthorizationCredentials | None = Depends(bearer_scheme)) -> Principal:
    ip, s = client_ip(request), get_settings()
    p = resolve(db, ip, api_key, bearer.credentials if bearer else None)
    request.state.credential = f"key:{p.api_key.prefix}" if p.api_key else p.credential
    limit = (p.api_key.rate_limit_per_min if p.api_key else None) or s.PUBLIC_API_RATE_PER_MIN
    ok, left, reset = rate_limit.api_by_credential.take(p.credential, limit)
    request.state.rate = (limit, left, reset)
    if not ok:
        raise _too_many(f"Rate limit of {limit} requests per minute exceeded", reset)
    ok, _, reset = rate_limit.api_by_org.take(str(p.organization_id), s.PUBLIC_API_ORG_RATE_PER_MIN)
    if not ok:
        raise _too_many("Rate limit of the organization exceeded", reset)
    if p.api_key is not None:
        api_keys.touch(db, p.api_key, ip)
    api_keys.mark_session(db, p.api_key)
    return p


class Require:
    """Permission gate. ``sensitive`` adds the stricter limit for operations that act
    on drones, start expensive jobs or manage credentials."""

    def __init__(self, permission: str, *, sensitive: bool = False, users_only: bool = False):
        roles_with(permission)  # fail at import time on a typo
        self.permission, self.sensitive, self.users_only = permission, sensitive, users_only

    def __call__(self, request: Request, p: Principal = Depends(authenticate), db: Session = Depends(get_db)) -> Principal:
        if self.users_only and p.api_key is not None:
            self._record_denied(request, db, p)
            raise PublicError(403, "USER_REQUIRED", "API keys cannot manage API keys; sign in as an administrator")
        if not has_permission(p.role, self.permission):
            self._record_denied(request, db, p)
            raise PublicError(403, "FORBIDDEN", f"Role {p.role} lacks the permission {self.permission}")
        if self.sensitive:
            limit = get_settings().PUBLIC_API_SENSITIVE_PER_MIN
            ok, _, reset = rate_limit.api_sensitive.take(p.credential, limit)
            if not ok:
                raise _too_many(f"This operation is limited to {limit} requests per minute", reset)
        return p

    def _record_denied(self, request: Request, db: Session, p: Principal) -> None:
        if request.method not in SAFE_METHODS:
            AuditRepository(db).record(p.user.id, "access_denied", "api", ip_address=client_ip(request), outcome="denied",
                                       metadata={"method": request.method, "path": request.url.path, "required": self.permission, "role": p.role})
