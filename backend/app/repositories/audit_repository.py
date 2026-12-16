import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.models.audit_log import AuditLog
from app.models.user import User


class AuditRepository:
    """Append-only writer. There is deliberately no update or delete method; the
    database trigger enforces the same rule for any other code path."""

    def __init__(self, db: Session):
        self.db = db

    def record(
        self,
        user_id: uuid.UUID | None,
        action: str,
        resource: str,
        resource_id: str | None = None,
        ip_address: str | None = None,
        metadata: dict[str, Any] | None = None,
        outcome: str = "success",
        organization_id: uuid.UUID | None = None,
        user_email: str | None = None,
        commit: bool = True,
    ) -> AuditLog:
        if user_id is not None and (organization_id is None or user_email is None):
            actor = self.db.get(User, user_id)
            if actor is not None:
                organization_id = organization_id or actor.organization_id
                user_email = user_email or actor.email
        entry = AuditLog(
            user_id=user_id,
            organization_id=organization_id,
            user_email=user_email,
            action=action,
            resource=resource,
            resource_id=resource_id,
            outcome=outcome,
            ip_address=ip_address,
            event_metadata=metadata or {},
        )
        self.db.add(entry)
        if commit:
            self.db.commit()
            self.db.refresh(entry)
        else:
            self.db.flush()
        return entry
