"""sprint 7-8: replay & reporting, perception, geofence enforcement

flight_events       persistent runtime safety log (geofence / RTH / recovery / battery / link)
mission_reports     PDF + JSON + CSV report jobs and their stored artifacts
media_exports       MP4 clip / PNG snapshot export jobs
ml_models           perception models: validation + deployment state
safe_landing_sites  GPS-tagged recovery sites
recovery_policies   per-organization geofence / link-loss / low-battery policy

Revision ID: f3c7a9d2b501
Revises: e8a4c2f61b37
Create Date: 2026-12-11 10:00:00

"""
from typing import Sequence, Union

import geoalchemy2
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "f3c7a9d2b501"
down_revision: Union[str, None] = "e8a4c2f61b37"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

UUID = postgresql.UUID(as_uuid=True)
JSONB = postgresql.JSONB(astext_type=sa.Text())
TS = sa.DateTime(timezone=True)


def _org():
    return sa.Column("organization_id", UUID, sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)


def _user(name: str):
    return sa.Column(name, UUID, sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


def upgrade() -> None:
    op.create_table(
        "flight_events",
        sa.Column("id", UUID, primary_key=True),
        _org(),
        sa.Column("mission_id", UUID, sa.ForeignKey("missions.id", ondelete="SET NULL"), nullable=True),
        sa.Column("drone_id", UUID, sa.ForeignKey("drones.id", ondelete="SET NULL"), nullable=True),
        sa.Column("geofence_id", UUID, sa.ForeignKey("geofences.id", ondelete="SET NULL"), nullable=True),
        sa.Column("occurred_at", TS, nullable=False),
        sa.Column("kind", sa.String(40), nullable=False, index=True),
        sa.Column("severity", sa.String(10), nullable=False, server_default="info"),
        sa.Column("source", sa.String(12), nullable=False),
        sa.Column("message", sa.Text(), nullable=False, server_default=""),
        sa.Column("latitude", sa.Float(), nullable=True),
        sa.Column("longitude", sa.Float(), nullable=True),
        sa.Column("altitude", sa.Float(), nullable=True),
        sa.Column("response_status", sa.String(40), nullable=True),
        sa.Column("details", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("created_at", TS, server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("source IN ('simulation', 'hardware', 'demo', 'operator', 'system')", name="ck_flight_events_source"),
        sa.CheckConstraint("severity IN ('info', 'warning', 'critical')", name="ck_flight_events_severity"),
    )
    op.create_index("ix_flight_events_mission_time", "flight_events", ["mission_id", "occurred_at"])
    op.create_index("ix_flight_events_drone_time", "flight_events", ["drone_id", "occurred_at"])

    states = "('queued', 'running', 'completed', 'failed', 'cancelled')"
    op.create_table(
        "mission_reports",
        sa.Column("id", UUID, primary_key=True),
        _org(),
        sa.Column("mission_id", UUID, sa.ForeignKey("missions.id", ondelete="CASCADE"), nullable=False, index=True),
        _user("requested_by"),
        sa.Column("status", sa.String(12), nullable=False, server_default="queued"),
        sa.Column("progress", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("stage", sa.String(60), nullable=True),
        sa.Column("sections", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("data_source", sa.String(12), nullable=True),
        sa.Column("artifacts", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("generation_ms", sa.Float(), nullable=True),
        sa.Column("created_at", TS, server_default=sa.func.now(), nullable=False),
        sa.Column("completed_at", TS, nullable=True),
        sa.CheckConstraint(f"status IN {states}", name="ck_mission_reports_status"),
    )
    op.create_table(
        "media_exports",
        sa.Column("id", UUID, primary_key=True),
        _org(),
        sa.Column("mission_id", UUID, sa.ForeignKey("missions.id", ondelete="CASCADE"), nullable=False, index=True),
        _user("requested_by"),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("status", sa.String(12), nullable=False, server_default="queued"),
        sa.Column("progress", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("start_at", TS, nullable=False),
        sa.Column("end_at", TS, nullable=True),
        sa.Column("params", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("storage_key", sa.String(300), nullable=True),
        sa.Column("size_bytes", sa.Integer(), nullable=True),
        sa.Column("result", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", TS, server_default=sa.func.now(), nullable=False),
        sa.Column("completed_at", TS, nullable=True),
        sa.CheckConstraint(f"status IN {states}", name="ck_media_exports_status"),
        sa.CheckConstraint("kind IN ('clip', 'snapshot')", name="ck_media_exports_kind"),
    )
    op.create_table(
        "ml_models",
        sa.Column("id", UUID, primary_key=True),
        _org(),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("task", sa.String(20), nullable=False, server_default="detection"),
        sa.Column("output_format", sa.String(20), nullable=False, server_default="yolov8"),
        sa.Column("original_filename", sa.String(200), nullable=False),
        sa.Column("file_path", sa.String(300), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("bundled", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("status", sa.String(24), nullable=False, server_default="uploaded"),
        sa.Column("confidence_threshold", sa.Float(), nullable=False, server_default="0.35"),
        sa.Column("labels", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("contract", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("validation", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("deployment", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        _user("uploaded_by"),
        sa.Column("created_at", TS, server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", TS, server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("status IN ('uploaded', 'validating', 'validation_failed', 'simulation_validated', 'ready_for_deployment', "
                           "'deployed', 'disabled')", name="ck_ml_models_status"),
        sa.CheckConstraint("task IN ('detection', 'classification')", name="ck_ml_models_task"),
        sa.CheckConstraint("confidence_threshold > 0 AND confidence_threshold < 1", name="ck_ml_models_threshold"),
    )
    op.create_index("uq_ml_models_org_name_version", "ml_models", ["organization_id", "name", "version"], unique=True)
    op.create_table(
        "safe_landing_sites",
        sa.Column("id", UUID, primary_key=True),
        _org(),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("latitude", sa.Float(), nullable=False),
        sa.Column("longitude", sa.Float(), nullable=False),
        sa.Column("location", geoalchemy2.Geography(geometry_type="POINT", srid=4326), nullable=False),
        sa.Column("altitude_m", sa.Float(), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("availability", sa.String(12), nullable=False, server_default="available"),
        sa.Column("safety_class", sa.String(16), nullable=False, server_default="primary"),
        sa.Column("notes", sa.Text(), nullable=True),
        _user("created_by"),
        sa.Column("created_at", TS, server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", TS, server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("availability IN ('available', 'occupied', 'unavailable')", name="ck_landing_sites_availability"),
        sa.CheckConstraint("safety_class IN ('primary', 'secondary', 'emergency_only')", name="ck_landing_sites_class"),
        sa.CheckConstraint("latitude BETWEEN -90 AND 90 AND longitude BETWEEN -180 AND 180", name="ck_landing_sites_latlon"),
    )
    op.create_table(
        "recovery_policies",
        sa.Column("organization_id", UUID, sa.ForeignKey("organizations.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("geofence_action", sa.String(12), nullable=False, server_default="rtl"),
        sa.Column("geofence_grace_s", sa.Float(), nullable=False, server_default="5"),
        sa.Column("link_loss_timeout_s", sa.Float(), nullable=False, server_default="10"),
        sa.Column("link_loss_action", sa.String(20), nullable=False, server_default="safe_site"),
        sa.Column("low_battery_pct", sa.Float(), nullable=False, server_default="30"),
        sa.Column("battery_reserve_pct", sa.Float(), nullable=False, server_default="15"),
        sa.Column("low_battery_action", sa.String(20), nullable=False, server_default="safe_site"),
        _user("updated_by"),
        sa.Column("updated_at", TS, server_default=sa.func.now(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("recovery_policies")
    op.drop_table("safe_landing_sites")
    op.drop_index("uq_ml_models_org_name_version", table_name="ml_models")
    op.drop_table("ml_models")
    op.drop_table("media_exports")
    op.drop_table("mission_reports")
    op.drop_index("ix_flight_events_drone_time", table_name="flight_events")
    op.drop_index("ix_flight_events_mission_time", table_name="flight_events")
    op.drop_table("flight_events")
