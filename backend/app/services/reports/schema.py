"""The mission report data model. The JSON export is produced from these
models and validated against the JSON Schema generated from them; absent
data stays null and is listed in `missing`, never invented."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

SCHEMA_VERSION = "1.0"
SECTIONS = ("summary", "coverage", "drones", "detections", "incidents", "battery")


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MissionSummary(_M):
    mission_id: str
    name: str
    type: str
    status: str
    execution_mode: str
    data_source: Literal["simulation", "hardware", "demo", "mixed", "none"]
    start: str
    end: str
    duration_s: float = Field(ge=0)
    drone_count: int = Field(ge=0)
    detection_count: int = Field(ge=0)
    incident_count: int = Field(ge=0)


class Coverage(_M):
    aoi: dict[str, Any] | None
    aoi_area_m2: float | None
    covered_area_m2: float | None
    coverage_pct: float | None
    swath_m: float | None
    swath_source: str | None
    geofences: list[dict[str, Any]]
    trajectories: dict[str, list[list[float]]]  # drone_id -> [[lon, lat], ...] (decimated)


class DroneStats(_M):
    drone_id: str
    name: str
    source: str
    samples: int = Field(ge=0)
    first_t: float | None
    last_t: float | None
    flight_duration_s: float | None = Field(default=None, ge=0)
    distance_m: float | None = Field(default=None, ge=0)
    max_altitude_m: float | None
    max_speed_ms: float | None
    battery_start_pct: float | None
    battery_end_pct: float | None
    battery_used_pct: float | None
    telemetry_gaps: int = Field(ge=0)
    status: str


class DetectionRow(_M):
    id: str
    at: str
    t: float
    label: str
    confidence: float = Field(ge=0, le=1)
    drone_id: str | None
    latitude: float | None
    longitude: float | None
    location_error: str | None
    provider: str
    review_status: str


class IncidentRow(_M):
    t: float
    kind: str
    category: str
    severity: Literal["info", "warning", "critical"]
    drone_id: str | None
    message: str
    derived: bool = False


class BatteryPoint(_M):
    t: float
    soc: float = Field(ge=0, le=100)


class BatteryLog(_M):
    drone_id: str
    points: list[BatteryPoint]
    low_battery_events: list[IncidentRow]
    recovery_events: list[IncidentRow]


class MissionReportData(_M):
    schema_version: Literal["1.0"] = SCHEMA_VERSION
    report_id: str
    generated_at: str
    generator: str = "Drone MatrX"
    sections: list[str]
    summary: MissionSummary
    coverage: Coverage | None
    drones: list[DroneStats]
    detections: list[DetectionRow]
    incidents: list[IncidentRow]
    battery: list[BatteryLog]
    missing: list[str]


def json_schema() -> dict[str, Any]:
    s = MissionReportData.model_json_schema()
    s["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    s["$id"] = f"https://dronematrx.local/schemas/mission-report-{SCHEMA_VERSION}.json"
    return s


def validate(data: dict[str, Any]) -> MissionReportData:
    """Raises pydantic.ValidationError when the document does not match the schema."""
    return MissionReportData.model_validate(data)
