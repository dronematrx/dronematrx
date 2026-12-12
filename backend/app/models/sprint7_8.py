"""Sprint 7 (replay & reporting) and Sprint 8 (perception & geofence
enforcement) persistence. Everything references the existing organizations,
missions, drones, users and geofences rows.
"""
import uuid
from datetime import datetime

from geoalchemy2 import Geography
from sqlalchemy import Boolean, CheckConstraint, DateTime, Float, ForeignKey, Index, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

EVENT_SOURCES = ("simulation", "hardware", "demo", "operator", "system")
EVENT_SEVERITIES = ("info", "warning", "critical")
JOB_STATES = ("queued", "running", "completed", "failed", "cancelled")
EXPORT_KINDS = ("clip", "snapshot")
MODEL_STATES = ("uploaded", "validating", "validation_failed", "simulation_validated", "ready_for_deployment", "deployed", "disabled")
MODEL_TASKS = ("detection", "classification")
SITE_AVAILABILITY = ("available", "occupied", "unavailable")
SITE_CLASSES = ("primary", "secondary", "emergency_only")


class FlightEvent(Base):
    """Persistent runtime safety/operations log: geofence breaches, automatic
    RTH, recovery decisions, battery and link events. Replay and reports merge
    it with mission_state_history, drone_commands, detections and
    simulation_events (it does not replace them)."""

    __tablename__ = "flight_events"
    __table_args__ = (
        CheckConstraint(f"source IN {EVENT_SOURCES}", name="ck_flight_events_source"),
        CheckConstraint(f"severity IN {EVENT_SEVERITIES}", name="ck_flight_events_severity"),
        Index("ix_flight_events_mission_time", "mission_id", "occurred_at"),
        Index("ix_flight_events_drone_time", "drone_id", "occurred_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    mission_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("missions.id", ondelete="SET NULL"), nullable=True)
    drone_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("drones.id", ondelete="SET NULL"), nullable=True)
    geofence_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("geofences.id", ondelete="SET NULL"), nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    kind: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    severity: Mapped[str] = mapped_column(String(10), nullable=False, default="info")
    source: Mapped[str] = mapped_column(String(12), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False, default="")
    latitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    longitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    altitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    response_status: Mapped[str | None] = mapped_column(String(40), nullable=True)
    details: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class MissionReport(Base):
    """A generated mission report (PDF + JSON + CSV) and its job state."""

    __tablename__ = "mission_reports"
    __table_args__ = (CheckConstraint(f"status IN {JOB_STATES}", name="ck_mission_reports_status"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    mission_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("missions.id", ondelete="CASCADE"), index=True)
    requested_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="queued")
    progress: Mapped[int] = mapped_column(Integer, default=0)
    stage: Mapped[str | None] = mapped_column(String(60), nullable=True)
    sections: Mapped[list] = mapped_column(JSONB, default=list)
    data_source: Mapped[str | None] = mapped_column(String(12), nullable=True)  # simulation | live | mixed | none
    artifacts: Mapped[dict] = mapped_column(JSONB, default=dict)  # name -> {key, size, sha256, content_type}
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    generation_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class MediaExport(Base):
    """An MP4 clip or PNG snapshot exported from a mission recording."""

    __tablename__ = "media_exports"
    __table_args__ = (
        CheckConstraint(f"status IN {JOB_STATES}", name="ck_media_exports_status"),
        CheckConstraint(f"kind IN {EXPORT_KINDS}", name="ck_media_exports_kind"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    mission_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("missions.id", ondelete="CASCADE"), index=True)
    requested_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    kind: Mapped[str] = mapped_column(String(10), nullable=False)
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="queued")
    progress: Mapped[int] = mapped_column(Integer, default=0)
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    end_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    params: Mapped[dict] = mapped_column(JSONB, default=dict)
    storage_key: Mapped[str | None] = mapped_column(String(300), nullable=True)
    size_bytes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    result: Mapped[dict] = mapped_column(JSONB, default=dict)  # duration, feeds used / missing, elapsed
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class MlModel(Base):
    """A perception model (bundled or uploaded) and its validation/deployment state."""

    __tablename__ = "ml_models"
    __table_args__ = (
        CheckConstraint(f"status IN {MODEL_STATES}", name="ck_ml_models_status"),
        CheckConstraint(f"task IN {MODEL_TASKS}", name="ck_ml_models_task"),
        CheckConstraint("confidence_threshold > 0 AND confidence_threshold < 1", name="ck_ml_models_threshold"),
        Index("uq_ml_models_org_name_version", "organization_id", "name", "version", unique=True),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    task: Mapped[str] = mapped_column(String(20), nullable=False, default="detection")
    output_format: Mapped[str] = mapped_column(String(20), nullable=False, default="yolov8")  # yolov8 | classifier
    original_filename: Mapped[str] = mapped_column(String(200), nullable=False)
    file_path: Mapped[str] = mapped_column(String(300), nullable=False)  # relative to MODEL_STORE_DIR, server-side only
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    bundled: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="uploaded")
    confidence_threshold: Mapped[float] = mapped_column(Float, nullable=False, default=0.35)
    labels: Mapped[list] = mapped_column(JSONB, default=list)
    contract: Mapped[dict] = mapped_column(JSONB, default=dict)  # inputs / outputs / opset
    validation: Mapped[dict] = mapped_column(JSONB, default=dict)  # last structural + inference + simulation results
    deployment: Mapped[dict] = mapped_column(JSONB, default=dict)  # targets, deployed_at, by
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class SafeLandingSite(Base):
    __tablename__ = "safe_landing_sites"
    __table_args__ = (
        CheckConstraint(f"availability IN {SITE_AVAILABILITY}", name="ck_landing_sites_availability"),
        CheckConstraint(f"safety_class IN {SITE_CLASSES}", name="ck_landing_sites_class"),
        CheckConstraint("latitude BETWEEN -90 AND 90 AND longitude BETWEEN -180 AND 180", name="ck_landing_sites_latlon"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    latitude: Mapped[float] = mapped_column(Float, nullable=False)
    longitude: Mapped[float] = mapped_column(Float, nullable=False)
    location: Mapped[object] = mapped_column(Geography(geometry_type="POINT", srid=4326), nullable=False)
    altitude_m: Mapped[float | None] = mapped_column(Float, nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    availability: Mapped[str] = mapped_column(String(12), nullable=False, default="available")
    safety_class: Mapped[str] = mapped_column(String(16), nullable=False, default="primary")
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class RecoveryPolicy(Base):
    """Per-organization geofence / link-loss / low-battery policy."""

    __tablename__ = "recovery_policies"

    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), primary_key=True)
    geofence_action: Mapped[str] = mapped_column(String(12), nullable=False, default="rtl")  # rtl | alert_only
    geofence_grace_s: Mapped[float] = mapped_column(Float, nullable=False, default=5.0)
    link_loss_timeout_s: Mapped[float] = mapped_column(Float, nullable=False, default=10.0)
    link_loss_action: Mapped[str] = mapped_column(String(20), nullable=False, default="safe_site")  # safe_site | vehicle_failsafe
    low_battery_pct: Mapped[float] = mapped_column(Float, nullable=False, default=30.0)
    battery_reserve_pct: Mapped[float] = mapped_column(Float, nullable=False, default=15.0)
    low_battery_action: Mapped[str] = mapped_column(String(20), nullable=False, default="safe_site")  # safe_site | rtl | vehicle_failsafe
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
