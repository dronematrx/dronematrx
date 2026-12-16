"""sprint 9-10: analytics & settings, RBAC hardening, notifications, offline sync

audit_logs            + organization_id, user_email, outcome; append-only trigger
organizations         + profile, contact, timezone, preferences, operational defaults, logo
users                 + token_version (immediate token revocation), deactivated_at
geofences             + description, updated_at
user_invitations      one-time hashed invite tokens
notifications         persistent notification history (+ notification_states per user)
plugin_configs        integration registry state (non-secret settings only)
offline_sync_ops      idempotency record of replayed offline operations

Revision ID: b7d4e1f9a2c3
Revises: f3c7a9d2b501
Create Date: 2026-12-15 10:00:00

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.models.audit_log import APPEND_ONLY_FUNCTION, APPEND_ONLY_TRIGGER

revision: str = "b7d4e1f9a2c3"
down_revision: Union[str, None] = "f3c7a9d2b501"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

UUID = postgresql.UUID(as_uuid=True)
JSONB = postgresql.JSONB(astext_type=sa.Text())
TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    # ---------------------------------------------------------------- audit_logs
    op.add_column("audit_logs", sa.Column("organization_id", UUID, sa.ForeignKey("organizations.id", ondelete="SET NULL"), nullable=True))
    op.add_column("audit_logs", sa.Column("user_email", sa.String(255), nullable=True))
    op.add_column("audit_logs", sa.Column("outcome", sa.String(10), nullable=False, server_default="success"))
    op.create_check_constraint("ck_audit_logs_outcome", "audit_logs", "outcome IN ('success', 'denied', 'failure')")
    op.execute("UPDATE audit_logs a SET organization_id = u.organization_id, user_email = u.email FROM users u WHERE a.user_id = u.id")
    op.create_index("ix_audit_logs_org_time", "audit_logs", ["organization_id", "timestamp"])
    op.execute(APPEND_ONLY_FUNCTION)
    op.execute(APPEND_ONLY_TRIGGER)

    # ---------------------------------------------------------------- organizations
    for col in (sa.Column("description", sa.Text(), nullable=True),
                sa.Column("contact_email", sa.String(255), nullable=True),
                sa.Column("contact_phone", sa.String(40), nullable=True),
                sa.Column("address", sa.Text(), nullable=True),
                sa.Column("website", sa.String(255), nullable=True),
                sa.Column("timezone", sa.String(64), nullable=False, server_default="UTC"),
                sa.Column("preferences", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
                sa.Column("operational_defaults", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
                sa.Column("logo_data", sa.LargeBinary(), nullable=True),
                sa.Column("logo_type", sa.String(30), nullable=True),
                sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=True)):
        op.add_column("organizations", col)

    # ---------------------------------------------------------------- users / geofences
    op.add_column("users", sa.Column("token_version", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("users", sa.Column("deactivated_at", TS, nullable=True))
    op.add_column("geofences", sa.Column("description", sa.String(500), nullable=True))
    op.add_column("geofences", sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=True))

    # ---------------------------------------------------------------- new tables
    op.create_table(
        "user_invitations",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("organization_id", UUID, sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("email", sa.String(255), nullable=False),
        sa.Column("full_name", sa.String(255), nullable=False, server_default=""),
        sa.Column("role", sa.String(20), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("invited_by", UUID, sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("expires_at", TS, nullable=False),
        sa.Column("accepted_at", TS, nullable=True),
        sa.Column("revoked_at", TS, nullable=True),
        sa.Column("created_at", TS, server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("role IN ('ADMIN', 'OPERATOR', 'OBSERVER', 'ANALYST')", name="ck_invitation_role"),
    )
    op.create_table(
        "notifications",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("organization_id", UUID, sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True),
        sa.Column("category", sa.String(20), nullable=False),
        sa.Column("severity", sa.String(10), nullable=False, server_default="info"),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("body", sa.Text(), nullable=False, server_default=""),
        sa.Column("drone_id", UUID, sa.ForeignKey("drones.id", ondelete="SET NULL"), nullable=True),
        sa.Column("mission_id", UUID, sa.ForeignKey("missions.id", ondelete="SET NULL"), nullable=True),
        sa.Column("source", sa.String(20), nullable=False, server_default="system"),
        sa.Column("dedupe_key", sa.String(160), nullable=False),
        sa.Column("details", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("min_role", sa.String(20), nullable=True),
        sa.Column("created_at", TS, server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("category IN ('drone', 'battery', 'connection', 'mission', 'mission_complete', 'mission_failed', "
                           "'geofence', 'system', 'plugin', 'security')", name="ck_notification_category"),
        sa.CheckConstraint("severity IN ('info', 'success', 'warning', 'error')", name="ck_notification_severity"),
        sa.UniqueConstraint("organization_id", "dedupe_key", name="uq_notification_dedupe"),
    )
    op.create_index("ix_notifications_org_time", "notifications", ["organization_id", "created_at"])
    op.create_table(
        "notification_states",
        sa.Column("notification_id", UUID, sa.ForeignKey("notifications.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("read_at", TS, nullable=True),
        sa.Column("archived_at", TS, nullable=True),
    )
    op.create_table(
        "plugin_configs",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("organization_id", UUID, sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("plugin_key", sa.String(40), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("config", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("last_checked_at", TS, nullable=True),
        sa.Column("last_success_at", TS, nullable=True),
        sa.Column("last_status", sa.String(12), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("updated_by", UUID, sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("updated_at", TS, server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("organization_id", "plugin_key", name="uq_plugin_config"),
    )
    op.create_table(
        "offline_sync_ops",
        sa.Column("client_op_id", sa.String(80), primary_key=True),
        sa.Column("organization_id", UUID, sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("kind", sa.String(40), nullable=False),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("result", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("client_created_at", TS, nullable=True),
        sa.Column("received_at", TS, server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("status IN ('applied', 'conflict', 'rejected')", name="ck_offline_sync_status"),
    )


def downgrade() -> None:
    for t in ("offline_sync_ops", "plugin_configs", "notification_states", "notifications", "user_invitations"):
        op.drop_table(t)
    op.drop_column("geofences", "updated_at")
    op.drop_column("geofences", "description")
    op.drop_column("users", "deactivated_at")
    op.drop_column("users", "token_version")
    for c in ("updated_at", "logo_type", "logo_data", "operational_defaults", "preferences", "timezone", "website", "address",
              "contact_phone", "contact_email", "description"):
        op.drop_column("organizations", c)
    op.execute("DROP TRIGGER IF EXISTS trg_audit_logs_append_only ON audit_logs")
    op.execute("DROP FUNCTION IF EXISTS audit_logs_append_only()")
    op.drop_index("ix_audit_logs_org_time", table_name="audit_logs")
    op.drop_constraint("ck_audit_logs_outcome", "audit_logs", type_="check")
    for c in ("outcome", "user_email", "organization_id"):
        op.drop_column("audit_logs", c)
