from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core import rate_limit
from app.core.permissions import permissions_for
from app.db.session import get_db
from app.models.user import User
from app.repositories.audit_repository import AuditRepository
from app.repositories.user_repository import UserRepository
from app.schemas.user import LoginRequest, TokenResponse, UserOut
from app.services import user_admin
from app.services.auth_service import AuthService, InvalidCredentialsError

router = APIRouter(prefix="/auth", tags=["auth"])


def _ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def _too_many(seconds: float) -> HTTPException:
    return HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="Too many attempts; try again later",
                         headers={"Retry-After": str(int(seconds) + 1)})


@router.post("/login", response_model=TokenResponse)
def login(payload: LoginRequest, request: Request, db: Session = Depends(get_db)) -> TokenResponse:
    ip = _ip(request) or "unknown"
    account = payload.email.lower()
    wait = max(rate_limit.login_by_ip.blocked(ip), rate_limit.login_failures_by_account.blocked(account))
    if wait:
        AuditRepository(db).record(None, "login_rate_limited", "auth", ip_address=ip, metadata={"email": account}, outcome="denied")
        raise _too_many(wait)
    rate_limit.login_by_ip.hit(ip)

    service = AuthService(db)
    try:
        user = service.authenticate(payload.email, payload.password)
    except InvalidCredentialsError:
        rate_limit.login_failures_by_account.hit(account)
        known = UserRepository(db).get_by_email(account)
        # The e-mail is recorded for investigation; the response never says whether it exists.
        AuditRepository(db).record(known.id if known else None, "login_failed", "auth", ip_address=ip,
                                   metadata={"email": account}, outcome="failure",
                                   organization_id=known.organization_id if known else None, user_email=account)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password")

    access_token, refresh_token = service.issue_tokens(user)
    AuditRepository(db).record(user_id=user.id, action="login", resource="auth", resource_id=str(user.id), ip_address=ip)
    return TokenResponse(access_token=access_token, refresh_token=refresh_token, user=UserOut.model_validate(user))


@router.post("/logout", status_code=204, response_class=Response, response_model=None)
def logout(request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> None:
    """Revokes every token issued to this user so far (token_version bump)."""
    user.token_version = (user.token_version or 0) + 1
    db.add(user)
    AuditRepository(db).record(user.id, "logout", "auth", resource_id=str(user.id), ip_address=_ip(request))
    from app.services.notifications import dispatcher
    dispatcher.revoke_user(str(user.id))  # open sockets of this user close (code 4401)


class MeOut(UserOut):
    permissions: list[str]
    organization_name: str | None = None


@router.get("/me", response_model=MeOut)
def read_me(current_user: User = Depends(get_current_user)) -> MeOut:
    base = UserOut.model_validate(current_user).model_dump()
    org = current_user.organization
    return MeOut(**base, permissions=permissions_for(current_user.role), organization_name=org.name if org else None)


class AcceptInviteIn(BaseModel):
    token: str = Field(min_length=20, max_length=200)
    password: str = Field(min_length=10, max_length=128)
    full_name: str | None = Field(default=None, max_length=255)


@router.post("/accept-invite", response_model=TokenResponse)
def accept_invite(payload: AcceptInviteIn, request: Request, db: Session = Depends(get_db)) -> TokenResponse:
    ip = _ip(request) or "unknown"
    wait = rate_limit.invite_by_ip.blocked(ip)
    if wait:
        raise _too_many(wait)
    rate_limit.invite_by_ip.hit(ip)
    user = user_admin.accept_invitation(db, payload.token, payload.password, payload.full_name, ip)
    access_token, refresh_token = AuthService(db).issue_tokens(user)
    return TokenResponse(access_token=access_token, refresh_token=refresh_token, user=UserOut.model_validate(user))
