import uuid

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.permissions import has_permission, roles_with
from app.core.security import decode_token
from app.db.session import get_db
from app.models.user import User
from app.repositories.audit_repository import AuditRepository
from app.repositories.user_repository import UserRepository

bearer_scheme = HTTPBearer(auto_error=False)

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    if credentials is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")

    try:
        payload = decode_token(credentials.credentials)
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token expired")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")

    if payload.get("type") != "access":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token type")

    try:
        user_id = uuid.UUID(str(payload.get("sub")))
    except ValueError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
    user = UserRepository(db).get(user_id)
    if user is None or not user.active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found or inactive")
    # Logout, deactivation, role and password changes bump token_version: older
    # tokens stop working at once instead of living until they expire.
    if int(payload.get("tv", 0)) != (user.token_version or 0):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session revoked")
    return user


def _deny(request: Request, db: Session, user: User, detail: str, needed: str) -> HTTPException:
    """Refused writes are security-relevant: record them (outcome=denied)."""
    if request.method not in SAFE_METHODS:
        try:
            AuditRepository(db).record(user.id, "access_denied", "api", resource_id=None,
                                       ip_address=request.client.host if request.client else None,
                                       metadata={"method": request.method, "path": request.url.path, "required": needed, "role": user.role},
                                       outcome="denied", organization_id=user.organization_id, user_email=user.email)
        except Exception:  # noqa: BLE001 - auditing must never turn a 403 into a 500
            db.rollback()
    return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)


class RequireRole:
    """Backend-enforced RBAC gate. Frontend button-hiding is UX only --
    every mutating/sensitive route depends on one of these.
    """

    def __init__(self, *allowed_roles: str):
        self.allowed_roles = set(allowed_roles)

    def __call__(self, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> User:
        if user.role not in self.allowed_roles:
            raise _deny(request, db, user, f"Role '{user.role}' is not permitted to perform this action", "role:" + ",".join(sorted(self.allowed_roles)))
        return user


class RequirePermission:
    """Gate on a named permission from app.core.permissions (single source of truth)."""

    def __init__(self, permission: str):
        roles_with(permission)  # fail at import time on a typo
        self.permission = permission

    def __call__(self, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> User:
        if not has_permission(user.role, self.permission):
            raise _deny(request, db, user, f"Role '{user.role}' lacks permission '{self.permission}'", self.permission)
        return user


# Convenience role gates matching the RBAC matrix:
#   ADMIN    - full access
#   OPERATOR - fleet management + mission operations
#   OBSERVER - read-only
#   ANALYST  - read telemetry, missions, analytics
require_admin = RequireRole("ADMIN")
require_fleet_write = RequireRole("ADMIN", "OPERATOR")
require_mission_write = RequireRole("ADMIN", "OPERATOR")
require_any_authenticated = RequireRole("ADMIN", "OPERATOR", "OBSERVER", "ANALYST")
