"""Request and response models of the public API. They are the contract: internal
columns are never returned just because they exist."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Annotated, Any, Generic, Literal, TypeVar

from fastapi import Query
from pydantic import AfterValidator, BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.v1.errors import PublicError
from app.schemas.common import GeoJSONPolygon
from app.schemas.mission_planning import ConstraintsStep, FlightParams, SensorType, TemplateName

T = TypeVar("T")


def to_utc(d: datetime) -> datetime:
    """Columns without a time zone hold UTC; every timestamp leaves the API with one."""
    return d.replace(tzinfo=timezone.utc) if d.tzinfo is None else d.astimezone(timezone.utc)


UtcDatetime = Annotated[datetime, AfterValidator(to_utc)]


class In(BaseModel):
    model_config = ConfigDict(extra="forbid")  # a misspelled field is an error, not silently ignored


class Item(BaseModel, Generic[T]):
    data: T


class Pagination(BaseModel):
    page: int
    page_size: int
    total: int
    total_pages: int


class Page(BaseModel, Generic[T]):
    data: list[T]
    pagination: Pagination


class ErrorBody(BaseModel):
    code: str = Field(examples=["MISSION_NOT_FOUND"])
    message: str = Field(examples=["Mission not found"])
    details: Any = None
    request_id: str | None = None


class ErrorOut(BaseModel):
    error: ErrorBody


_ERR = {
    401: "No credential, or a refused one", 403: "The credential's role lacks the permission", 404: "Not found in your organization",
    409: "The resource is not in a state that allows this", 422: "The request is not valid", 429: "Rate limit exceeded (see Retry-After)",
    503: "A backing service is unavailable",
}


def errors(*codes: int) -> dict:
    return {c: {"model": ErrorOut, "description": _ERR[c]} for c in sorted({401, 403, 422, 429, *codes})}


# ------------------------------------------------------------- pagination

class Paging:
    def __init__(self, page: int = Query(1, ge=1, le=100_000), page_size: int = Query(25, ge=1, le=100)):
        self.page, self.page_size = page, page_size

    def meta(self, total: int) -> Pagination:
        return Pagination(page=self.page, page_size=self.page_size, total=total, total_pages=-(-total // self.page_size))


def order_by(sort: str, allowed: dict[str, Any], tie: Any) -> list:
    """``sort=-created_at,name``: comma separated fields, ``-`` for descending."""
    out = []
    for part in filter(None, (s.strip() for s in sort.split(","))):
        col = allowed.get(part.lstrip("-"))
        if col is None:
            raise PublicError(422, "VALIDATION_ERROR", f"Cannot sort by '{part.lstrip('-')[:40]}'",
                              [{"field": "query.sort", "message": f"allowed: {', '.join(allowed)}"}])
        out.append(col.desc().nulls_last() if part.startswith("-") else col.asc().nulls_last())
    return [*out, tie]  # a stable order, so that no row is repeated or skipped between pages


def paginate(db: Session, stmt: Any, paging: Paging) -> tuple[list, int]:
    total = db.execute(select(func.count()).select_from(stmt.order_by(None).subquery())).scalar_one()
    rows = db.execute(stmt.offset((paging.page - 1) * paging.page_size).limit(paging.page_size)).all()
    return rows, total


def check_range(start: datetime | None, end: datetime | None, names: tuple[str, str]) -> None:
    if start and end and to_utc(start) >= to_utc(end):
        raise PublicError(422, "VALIDATION_ERROR", f"{names[0]} must be before {names[1]}")


# --------------------------------------------------------------- missions

MissionType = Literal["SAR", "AGRI", "INSPECT", "PATROL", "SURVEY", "OTHER"]
MissionStatus = Literal["draft", "planning", "validating", "armed", "active", "completed", "aborted"]
ConnectionStatus = Literal["connected", "stale", "offline", "no_telemetry"]


class DroneSelection(In):
    drone_ids: list[uuid.UUID] | None = Field(None, min_length=1, max_length=16, description="Drones of your fleet to assign")
    simulated_count: int | None = Field(None, ge=1, le=16, description="Simulation missions: let the platform place this many simulated drones on the area")
    required_sensors: list[SensorType] | None = Field(None, min_length=1, max_length=3, description="Default: the sensors of the template")


class MissionConfigIn(In):
    area: GeoJSONPolygon | None = Field(None, description="Area of interest: GeoJSON Polygon, [longitude, latitude] in WGS 84")
    template: TemplateName | None = Field(None, description="Task type; also sets default flight parameters and sensors")
    flight: FlightParams | None = None
    drones: DroneSelection | None = None
    constraints: ConstraintsStep | None = None


_AREA = {"type": "Polygon", "coordinates": [[[72.6412, 23.2138], [72.6448, 23.2138], [72.6448, 23.2174], [72.6412, 23.2174], [72.6412, 23.2138]]]}


class MissionCreateIn(MissionConfigIn):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"example": {
        "name": "North field survey", "execution_mode": "simulation", "template": "survey", "area": _AREA,
        "flight": {"altitude_m": 60, "speed_mps": 8, "overlap_pct": 60}, "drones": {"simulated_count": 2}}})
    name: str = Field(min_length=1, max_length=255)
    mission_type: MissionType | None = Field(None, description="Default: the type of the template, else OTHER")
    execution_mode: Literal["live", "simulation"] = "live"


class MissionUpdateIn(MissionConfigIn):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"example": {"name": "North field survey (evening)", "flight": {"altitude_m": 50}}})
    name: str | None = Field(None, min_length=1, max_length=255)
    mission_type: MissionType | None = None


class MissionOut(BaseModel):
    id: uuid.UUID
    fleet_id: uuid.UUID
    name: str
    mission_type: MissionType
    execution_mode: Literal["live", "simulation"]
    template: str | None
    status: MissionStatus
    created_at: UtcDatetime
    updated_at: UtcDatetime
    started_at: UtcDatetime | None
    ended_at: UtcDatetime | None


class MissionDetailOut(MissionOut):
    area: dict[str, Any] | None
    area_sq_m: float | None
    configuration: dict[str, Any] = Field(description="Saved sections: flight, sensors (assigned drones) and constraints")
    missing_steps: list[str] = Field(description="Sections still needed before the mission can be planned")


class AssignmentOut(BaseModel):
    drone_id: uuid.UUID | None
    drone_name: str
    task_count: int
    distance_m: float
    duration_s: float
    battery_end_pct: float


class CheckOut(BaseModel):
    code: str
    severity: Literal["error", "warning", "info"]
    message: str


class PlanOut(BaseModel):
    ready: bool = Field(description="True when no check failed; the mission can then be started")
    status: MissionStatus
    algorithm: str | None
    task_count: int
    assigned_count: int
    coverage_pct: float | None
    estimated_duration_s: float | None
    assignments: list[AssignmentOut]
    checks: list[CheckOut]


class StartIn(In):
    physics: Literal["gazebo", "sih"] = Field("gazebo", description="Simulation missions: full Gazebo world (at most 8 drones), or the lighter PX4 SIH physics, which cannot be paused")
    altitude_layers: int = Field(1, ge=1, le=8, description="Simulation missions: spread the fleet over this many altitudes, 10 m apart")


class ReasonIn(In):
    reason: str | None = Field(None, max_length=500)


class CommandResult(BaseModel):
    drone_id: uuid.UUID
    drone_name: str
    command: str
    accepted: bool
    message: str | None = None


ExecutionState = Literal["not_started", "starting", "running", "paused", "finished", "failed"]


class ActionOut(BaseModel):
    mission_id: uuid.UUID
    status: MissionStatus
    execution_state: ExecutionState
    simulation_id: uuid.UUID | None = None
    commands: list[CommandResult] = Field([], description="Live missions: what each drone answered")


class MissionDroneStatus(BaseModel):
    drone_id: uuid.UUID
    name: str
    connection_status: ConnectionStatus
    flight_mode: str | None
    battery: float | None
    current_task: str | None
    tasks_done: int
    tasks_total: int


class MissionStatusOut(BaseModel):
    mission_id: uuid.UUID
    status: MissionStatus
    execution_state: ExecutionState = Field(
        description="What is happening now. `paused` is not a mission status: a paused mission stays `active`.")
    simulation_id: uuid.UUID | None
    started_at: UtcDatetime | None
    ended_at: UtcDatetime | None
    tasks_total: int
    tasks_completed: int
    drones: list[MissionDroneStatus]
    error: str | None = None


class MissionEventOut(BaseModel):
    id: uuid.UUID
    event: str
    occurred_at: UtcDatetime
    mission_id: uuid.UUID | None
    drone_id: uuid.UUID | None
    severity: Literal["info", "warning", "critical"]
    message: str
    source: str | None
    data: dict[str, Any]


# ------------------------------------------------------------------ fleet

DroneKind = Literal["hardware", "simulated", "demo"]


class DroneOut(BaseModel):
    id: uuid.UUID
    fleet_id: uuid.UUID
    name: str
    uin: str | None
    vehicle_type: str
    model: str
    firmware: str
    kind: DroneKind = Field(description="demo: moved by the built-in kinematic simulator")
    status: str
    connection_status: ConnectionStatus
    battery: float
    mission_id: uuid.UUID | None
    last_telemetry_at: UtcDatetime | None


class PayloadOut(BaseModel):
    type: str
    name: str
    status: str


class DroneDetailOut(DroneOut):
    max_speed_mps: float
    endurance_minutes: float
    total_flight_hours: float
    battery_cycles: int
    payloads: list[PayloadOut]
    registered_at: UtcDatetime


class TelemetryOut(BaseModel):
    drone_id: uuid.UUID
    connection_status: ConnectionStatus
    age_s: float | None
    latitude: float | None
    longitude: float | None
    altitude: float
    ground_speed: float
    heading: float
    battery: float
    flight_mode: str
    armed: bool
    gps_status: str
    timestamp: UtcDatetime | None


class TelemetryPoint(BaseModel):
    timestamp: UtcDatetime
    latitude: float
    longitude: float
    altitude: float
    ground_speed: float
    heading: float
    battery: float
    link_type: str | None


class TelemetryHistory(BaseModel):
    drone_id: uuid.UUID
    start: UtcDatetime
    end: UtcDatetime
    samples: int = Field(description="Recorded samples in the window, before thinning out to max_points")
    points: list[TelemetryPoint]


class BatterySummary(BaseModel):
    average: float | None
    minimum: float | None
    below_threshold: int = Field(description="Drones at or below the organization's low-battery threshold")
    threshold: float


class FleetOut(BaseModel):
    id: uuid.UUID = Field(description="An organization has exactly one fleet; its id is the organization id")
    name: str
    drones_total: int
    by_connection: dict[str, int]
    by_status: dict[str, int]
    by_kind: dict[str, int]
    available: int
    on_mission: int
    battery: BatterySummary


class FleetIssue(BaseModel):
    drone_id: uuid.UUID
    name: str
    severity: Literal["warning", "critical"]
    code: Literal["CRITICAL_STATUS", "TELEMETRY_STALE", "LOW_BATTERY", "IN_MAINTENANCE"]
    message: str


class FleetHealthOut(BaseModel):
    fleet_id: uuid.UUID
    health: Literal["healthy", "degraded", "critical"]
    checked_at: UtcDatetime
    drones_checked: int = Field(description="Drones that are connected, on a mission, or in a critical state")
    issues: list[FleetIssue]


# ------------------------------------------------------------- detections

class MediaOut(BaseModel):
    kind: Literal["thumbnail"]
    path: str = Field(description="Relative to the API base URL; send the same credential")


class DetectionOut(BaseModel):
    id: uuid.UUID
    mission_id: uuid.UUID | None
    drone_id: uuid.UUID | None
    drone_name: str | None
    type: str = Field(description="Label reported by the model")
    confidence: float
    provider: str = Field(description="What produced it: a model, the simulator's detector, or `test_fixture`")
    test_fixture: bool = Field(description="True for generated test data, which is never a real sighting")
    latitude: float | None
    longitude: float | None
    detected_at: UtcDatetime
    received_at: UtcDatetime | None
    review_status: Literal["pending", "accepted", "rejected"]
    media: list[MediaOut]


class DetectionDetailOut(DetectionOut):
    bounding_box: dict[str, Any]
    location_error: str | None
    reviewed_at: UtcDatetime | None
    reject_reason: str | None


# ---------------------------------------------------------------- reports

class ReportIn(In):
    sections: list[str] | None = Field(None, min_length=1, description="Default: every section")


class ReportFile(BaseModel):
    name: str
    content_type: str | None
    size_bytes: int | None
    sha256: str | None


class ReportOut(BaseModel):
    id: uuid.UUID
    mission_id: uuid.UUID
    status: Literal["queued", "running", "completed", "failed", "cancelled"]
    progress: int
    sections: list[str]
    data_source: str | None = Field(description="What the mission was flown with: simulation, hardware, demo, mixed or none")
    files: list[ReportFile]
    error: str | None
    created_at: UtcDatetime
    completed_at: UtcDatetime | None


# --------------------------------------------------------------- API keys

class ApiKeyCreateIn(In):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"example": {"name": "Weather integration", "role": "OBSERVER", "expires_in_days": 90}})
    name: str = Field(min_length=1, max_length=100, pattern=r"\S")
    role: Literal["OPERATOR", "ANALYST", "OBSERVER"] = Field("OBSERVER", description="What the key may do. A key can never be ADMIN.")
    expires_in_days: int | None = Field(90, ge=1, le=730, description="null: the key does not expire")
    rate_limit_per_min: int | None = Field(None, ge=1, le=6000, description="null: the server default")


class RotateIn(In):
    overlap_hours: int = Field(0, ge=0, le=168, description="Keep the old key working this long. 0 revokes it at once.")


class ApiKeyOut(BaseModel):
    id: uuid.UUID
    name: str
    prefix: str = Field(description="Public part of the key, to recognise it")
    role: str
    state: Literal["active", "revoked", "expired", "owner_inactive"]
    owner_email: str | None
    rate_limit_per_min: int
    created_at: UtcDatetime
    expires_at: UtcDatetime | None
    revoked_at: UtcDatetime | None
    last_used_at: UtcDatetime | None
    request_count: int
    rotated_from_id: uuid.UUID | None


class ApiKeyCreatedOut(ApiKeyOut):
    api_key: str = Field(description="The full key. It is returned only here and cannot be shown again.")


class WhoAmIOut(BaseModel):
    organization_id: uuid.UUID
    organization_name: str
    fleet_id: uuid.UUID
    authenticated_with: Literal["api_key", "user_token"]
    api_key_name: str | None
    role: str
    permissions: list[str]
    rate_limit_per_min: int
