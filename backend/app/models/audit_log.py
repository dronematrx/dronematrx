import uuid
from datetime import datetime

from sqlalchemy import DDL, CheckConstraint, ForeignKey, Index, String, event, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

AUDIT_OUTCOMES = ("success", "denied", "failure")


class AuditLog(Base):
    """Append-only audit trail. Rows are never updated or deleted by the
    application; a database trigger rejects UPDATE/DELETE except the foreign-key
    nulling PostgreSQL performs when a user or organization is removed."""

    __tablename__ = "audit_logs"
    __table_args__ = (
        CheckConstraint(f"outcome IN {AUDIT_OUTCOMES}", name="ck_audit_logs_outcome"),
        Index("ix_audit_logs_org_time", "organization_id", "timestamp"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    organization_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("organizations.id", ondelete="SET NULL"), nullable=True)
    user_email: Mapped[str | None] = mapped_column(String(255), nullable=True)  # snapshot: survives user deletion
    action: Mapped[str] = mapped_column(String(100), nullable=False)
    resource: Mapped[str] = mapped_column(String(100), nullable=False)
    resource_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    outcome: Mapped[str] = mapped_column(String(10), nullable=False, default="success", server_default="success")
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    event_metadata: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    timestamp: Mapped[datetime] = mapped_column(server_default=func.now())

    actor: Mapped["User | None"] = relationship(back_populates="audit_logs")  # noqa: F821


APPEND_ONLY_FUNCTION = """
CREATE OR REPLACE FUNCTION audit_logs_append_only() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'audit_logs is append-only';
    END IF;
    -- Only the ON DELETE SET NULL of users/organizations may change a row.
    IF (NEW.id, NEW.action, NEW.resource, NEW.resource_id, NEW.outcome, NEW.ip_address,
        NEW.event_metadata, NEW.timestamp, NEW.user_email)
       IS DISTINCT FROM (OLD.id, OLD.action, OLD.resource, OLD.resource_id, OLD.outcome, OLD.ip_address,
        OLD.event_metadata, OLD.timestamp, OLD.user_email)
       OR (NEW.user_id IS NOT NULL AND NEW.user_id IS DISTINCT FROM OLD.user_id)
       OR (NEW.organization_id IS NOT NULL AND NEW.organization_id IS DISTINCT FROM OLD.organization_id) THEN
        RAISE EXCEPTION 'audit_logs is append-only';
    END IF;
    RETURN NEW;
END $$ LANGUAGE plpgsql;
"""
APPEND_ONLY_TRIGGER = (
    "CREATE TRIGGER trg_audit_logs_append_only BEFORE UPDATE OR DELETE ON audit_logs "
    "FOR EACH ROW EXECUTE FUNCTION audit_logs_append_only();"
)

event.listen(AuditLog.__table__, "after_create", DDL(APPEND_ONLY_FUNCTION))
event.listen(AuditLog.__table__, "after_create", DDL(APPEND_ONLY_TRIGGER))


@event.listens_for(AuditLog, "before_insert")
def _fill_actor_snapshot(mapper, connection, target: AuditLog) -> None:  # noqa: ARG001
    """Every audit row carries its organization and the actor's e-mail, however
    it was created (many call sites build AuditLog directly)."""
    if target.user_id is not None and (target.organization_id is None or target.user_email is None):
        row = connection.execute(
            text("SELECT organization_id, email FROM users WHERE id = :id"), {"id": target.user_id}
        ).first()
        if row is not None:
            target.organization_id = target.organization_id or row[0]
            target.user_email = target.user_email or row[1]
    if target.outcome is None:
        target.outcome = "success"
