"""Public fleet, drone and telemetry endpoints (read only)."""
from __future__ import annotations

import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.api.v1.deps import Principal, Require
from app.api.v1.errors import PublicError
from app.api.v1.schemas import (
    ConnectionStatus, DroneDetailOut, DroneKind, DroneOut, FleetHealthOut, FleetOut, Item, Page, Paging, TelemetryHistory, TelemetryOut, check_range,
    errors, order_by, to_utc,
)
from app.core.geo import geography_to_geojson
from app.db.session import get_db
from app.models.drone import Drone
from app.models.organization import Organization
from app.models.sprint7_8 import RecoveryPolicy
from app.repositories.drone_repository import DroneRepository
from app.services.mission_control import fleet as fleetsvc
from app.services.telemetry.store import TelemetryStore

router = APIRouter()
can_view = Require("fleet.view")
DroneStatus = Literal["online", "offline", "active", "maintenance", "warning", "critical"]
SORT_FIELDS = ("name", "battery", "status", "last_telemetry_at")


def _views(db: Session, p: Principal, request: Request) -> list[dict]:
    """The same live view Mission Control shows, including telemetry freshness."""
    return fleetsvc.fleet(db, p.organization_id, getattr(request.app.state, "runtime", None))["drones"]


def _kind(hardware: bool, simulated: bool) -> str:
    return "hardware" if hardware else "simulated" if simulated else "demo"


def _out(d: Drone, v: dict) -> dict:
    return {"id": d.id, "fleet_id": d.organization_id, "name": d.name, "uin": d.uin, "vehicle_type": d.vehicle_type, "model": d.model,
            "firmware": d.firmware, "kind": _kind(d.hardware, d.simulated), "status": v["status"], "connection_status": v["connection_state"],
            "battery": v["battery"], "mission_id": v["mission"]["mission_id"] if v["mission"] else None, "last_telemetry_at": v["last_telemetry_at"]}


def _low_battery(db: Session, org_id: uuid.UUID) -> float:
    pol = db.get(RecoveryPolicy, org_id)
    return pol.low_battery_pct if pol is not None else 30.0


def _drone(db: Session, p: Principal, request: Request, drone_id: uuid.UUID) -> tuple[Drone, dict]:
    d = DroneRepository(db).get(drone_id, p.organization_id)
    v = next((v for v in _views(db, p, request) if v["id"] == str(drone_id)), None) if d is not None else None
    if d is None or v is None:
        raise PublicError(404, "DRONE_NOT_FOUND", "Drone not found")
    return d, v


@router.get("/fleet", tags=["Fleet"], response_model=Item[FleetOut], responses=errors(), summary="Get the fleet summary")
def get_fleet(request: Request, p: Principal = Depends(can_view), db: Session = Depends(get_db)):
    """Counts and battery levels of all active drones."""
    rows, low = _views(db, p, request), _low_battery(db, p.organization_id)
    soc = [r["battery"] for r in rows if r["battery"] is not None]
    kinds = Counter(_kind(r["hardware"], r["simulated"]) for r in rows)
    return Item(data=FleetOut(
        id=p.organization_id, name=f"{db.get(Organization, p.organization_id).name} fleet", drones_total=len(rows),
        by_connection={k: sum(r["connection_state"] == k for r in rows) for k in ("connected", "stale", "offline", "no_telemetry")},
        by_status=dict(Counter(r["status"] for r in rows)), by_kind={k: kinds[k] for k in ("hardware", "simulated", "demo")},
        available=sum(r["connection_state"] == "connected" and r["status"] in ("online", "active") and r["mission"] is None for r in rows),
        on_mission=sum(r["mission"] is not None for r in rows),
        battery={"average": round(sum(soc) / len(soc), 1) if soc else None, "minimum": min(soc) if soc else None, "threshold": low,
                 "below_threshold": sum(b <= low for b in soc)}))


def _issues(r: dict, low: float) -> list[tuple[str, str, str]]:
    connected, busy, out = r["connection_state"] == "connected", r["mission"] is not None, []
    if r["status"] == "critical":
        out.append(("critical", "CRITICAL_STATUS", f"{r['name']} reports a critical state"))
    if busy and not connected:
        out.append(("critical" if r["mission"]["mission_status"] == "active" else "warning", "TELEMETRY_STALE",
                    f"{r['name']} is on a mission but its telemetry is {r['connection_state'].replace('_', ' ')}"))
    if connected and r["battery"] <= low:
        out.append(("critical" if r["battery"] <= low / 2 else "warning", "LOW_BATTERY", f"{r['name']} battery is at {r['battery']:.0f} %"))
    if busy and r["status"] == "maintenance":
        out.append(("warning", "IN_MAINTENANCE", f"{r['name']} is assigned to a mission but in maintenance"))
    return out


@router.get("/fleet/health", tags=["Fleet"], response_model=Item[FleetHealthOut], responses=errors(), summary="Get the fleet health")
def fleet_health(request: Request, p: Principal = Depends(can_view), db: Session = Depends(get_db)):
    """`critical` if any issue is critical, `degraded` if there are only warnings.
    Drones that are simply parked and switched off are not an issue."""
    low = _low_battery(db, p.organization_id)
    rows = [r for r in _views(db, p, request) if r["connection_state"] == "connected" or r["mission"] or r["status"] == "critical"]
    issues = [{"drone_id": r["id"], "name": r["name"], "severity": s, "code": c, "message": m} for r in rows for s, c, m in _issues(r, low)]
    worst = {i["severity"] for i in issues}
    return Item(data=FleetHealthOut(fleet_id=p.organization_id, checked_at=datetime.now(timezone.utc), drones_checked=len(rows), issues=issues,
                                    health="critical" if "critical" in worst else "degraded" if worst else "healthy"))


@router.get("/drones", tags=["Drones"], response_model=Page[DroneOut], responses=errors(), summary="List registered drones")
def list_drones(
    request: Request, paging: Paging = Depends(), p: Principal = Depends(can_view), db: Session = Depends(get_db),
    status: list[DroneStatus] | None = Query(None, description="Repeat the parameter for several values"),
    connection_status: ConnectionStatus | None = None, kind: DroneKind | None = None,
    max_battery: float | None = Query(None, ge=0, le=100, description="Only drones at or below this battery level"),
    q: str | None = Query(None, min_length=1, max_length=100, description="Text in the name, UIN or model"),
    sort: str = Query("name", max_length=100, description="`name`, `battery`, `status`, `last_telemetry_at`; `-` for descending"),
):
    order_by(sort, {k: Drone.name for k in SORT_FIELDS}, Drone.id)  # refuses unknown fields
    # Connection state and battery are live values that exist only in memory, so a fleet
    # (tens of drones) is filtered and sorted here rather than in SQL.
    by_id = {str(d.id): d for d in DroneRepository(db).list(p.organization_id)}
    rows = [_out(by_id[v["id"]], v) for v in _views(db, p, request) if v["id"] in by_id]
    rows = [r for r in rows if (not status or r["status"] in status) and (connection_status is None or r["connection_status"] == connection_status)
            and (kind is None or r["kind"] == kind) and (max_battery is None or r["battery"] <= max_battery)
            and (q is None or any(q.lower() in (r[f] or "").lower() for f in ("name", "uin", "model")))]
    rows.sort(key=lambda r: str(r["id"]))
    for part in reversed([s.strip() for s in sort.split(",") if s.strip()]):
        f = part.lstrip("-")
        known = sorted((r for r in rows if r[f] is not None), key=lambda r: r[f], reverse=part.startswith("-"))
        rows = known + [r for r in rows if r[f] is None]
    i = (paging.page - 1) * paging.page_size
    return Page(data=rows[i:i + paging.page_size], pagination=paging.meta(len(rows)))


@router.get("/drones/{drone_id}", tags=["Drones"], response_model=Item[DroneDetailOut], responses=errors(404), summary="Get a drone")
def get_drone(drone_id: uuid.UUID, request: Request, p: Principal = Depends(can_view), db: Session = Depends(get_db)):
    d, v = _drone(db, p, request, drone_id)
    return Item(data=DroneDetailOut(**_out(d, v), max_speed_mps=d.max_speed, endurance_minutes=d.endurance_minutes,
                                    total_flight_hours=d.total_flight_hours, battery_cycles=d.battery_cycles, registered_at=d.created_at,
                                    payloads=[{"type": x.type, "name": x.name, "status": x.status} for x in d.payloads]))


@router.get("/drones/{drone_id}/telemetry", tags=["Drones"], response_model=Item[TelemetryOut], responses=errors(404), summary="Get the latest telemetry")
def latest_telemetry(drone_id: uuid.UUID, request: Request, p: Principal = Depends(can_view), db: Session = Depends(get_db)):
    """The newest known values. Check `connection_status` and `age_s` before using them as a current position."""
    d, v = _drone(db, p, request, drone_id)
    lat, lon = v["latitude"], v["longitude"]
    if lat is None and d.location is not None:
        lon, lat = geography_to_geojson(d.location)["coordinates"][:2]
    return Item(data=TelemetryOut(drone_id=d.id, connection_status=v["connection_state"], age_s=v["telemetry_age_s"], latitude=lat, longitude=lon,
                                  altitude=v["altitude"], ground_speed=v["speed"], heading=v["heading"], battery=v["battery"],
                                  flight_mode=v["flight_mode"], armed=v["armed"], gps_status=v["gps_status"],
                                  timestamp=v["telemetry_timestamp"] or v["last_telemetry_at"]))


@router.get("/drones/{drone_id}/telemetry/history", tags=["Drones"], response_model=Item[TelemetryHistory], responses=errors(404),
            summary="Get recorded telemetry")
def telemetry_history(drone_id: uuid.UUID, request: Request, start: datetime | None = Query(None, description="Default: one hour before `end`"),
                      end: datetime | None = Query(None, description="Default: now"), max_points: int = Query(1000, ge=2, le=5000),
                      p: Principal = Depends(can_view), db: Session = Depends(get_db)):
    """Windows of at most 24 hours. Longer recordings are thinned out evenly to `max_points`; the first and last samples are always kept."""
    d, _ = _drone(db, p, request, drone_id)
    end = to_utc(end) if end else datetime.now(timezone.utc)
    start = to_utc(start) if start else end - timedelta(hours=1)
    check_range(start, end, ("start", "end"))
    if end - start > timedelta(hours=24):
        raise PublicError(422, "VALIDATION_ERROR", "The window is limited to 24 hours")
    rows, _ms = TelemetryStore(lambda: db).drone_window(db, d.id, start, end)
    n = len(rows)
    picked: list[dict[str, Any]] = rows if n <= max_points else [rows[round(i * (n - 1) / (max_points - 1))] for i in range(max_points)]
    return Item(data=TelemetryHistory(drone_id=d.id, start=start, end=end, samples=n, points=[
        {"timestamp": r["timestamp"], "latitude": r["lat"], "longitude": r["lon"], "altitude": r["alt"], "ground_speed": r["speed"],
         "heading": r["heading"], "battery": r["soc"], "link_type": r["link_type"]} for r in picked]))
