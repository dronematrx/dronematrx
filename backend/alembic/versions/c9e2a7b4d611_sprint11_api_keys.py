"""sprint 11: API keys of the public REST / WebSocket API

Revision ID: c9e2a7b4d611
Revises: b7d4e1f9a2c3
Create Date: 2026-12-18 09:00:00

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "c9e2a7b4d611"
down_revision: Union[str, None] = "b7d4e1f9a2c3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

UUID = postgresql.UUID(as_uuid=True)
TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "api_keys",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("organization_id", UUID, sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("owner_id", UUID, sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("prefix", sa.String(16), nullable=False, unique=True),
        sa.Column("key_hash", sa.String(64), nullable=False),
        sa.Column("role", sa.String(20), nullable=False),
        sa.Column("rate_limit_per_min", sa.Integer(), nullable=True),
        sa.Column("expires_at", TS, nullable=True),
        sa.Column("revoked_at", TS, nullable=True),
        sa.Column("revoked_by", UUID, sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("rotated_from_id", UUID, sa.ForeignKey("api_keys.id", ondelete="SET NULL"), nullable=True),
        sa.Column("request_count", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("last_used_at", TS, nullable=True),
        sa.Column("last_used_ip", sa.String(64), nullable=True),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("role IN ('OPERATOR', 'ANALYST', 'OBSERVER')", name="ck_api_keys_role"),
        sa.CheckConstraint("rate_limit_per_min IS NULL OR rate_limit_per_min > 0", name="ck_api_keys_rate"),
    )
    op.create_index("ix_api_keys_org_time", "api_keys", ["organization_id", "created_at"])


def downgrade() -> None:
    op.drop_table("api_keys")
