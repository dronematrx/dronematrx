"""Seed data for Sprint 7/8 tests: a recorded (simulated) mission."""
from __future__ import annotations

import contextlib
import math
import uuid
from datetime import datetime, timedelta, timezone

from app.core.geo import geojson_to_geography, point_to_geojson
from app.models import Detection, Drone, DroneTelemetry, Geofence, Mission, MissionStateHistory
from app.models.sprint7_8 import FlightEvent

LAT0, LON0 = 23.2400, 72.6500
T0 = datetime(2026, 12, 1, 10, 0, 0, tzinfo=timezone.utc)


def square(lat: float, lon: float, half_m: float) -> dict:
    dlat = half_m / 111_320
    dlon = half_m / (111_320 * math.cos(math.radians(lat)))
    ring = [[lon - dlon, lat - dlat], [lon + dlon, lat - dlat], [lon + dlon, lat + dlat], [lon - dlon, lat + dlat], [lon - dlon, lat - dlat]]
    return {"type": "Polygon", "coordinates": [ring]}


def make_drone(db, org, name: str, simulated: bool = True, hardware: bool = False, lat: float = LAT0, lon: float = LON0) -> Drone:
    d = Drone(organization_id=org.id, name=name, uin=f"{name}-{uuid.uuid4().hex[:6]}", model="x500", firmware="PX4 v1.15",
              status="online", battery=90, simulated=simulated, hardware=hardware, altitude=0,
              location=geojson_to_geography(point_to_geojson(lon, lat)), max_speed=12, endurance_minutes=25)
    db.add(d)
    db.commit()
    db.refresh(d)
    return d


def seed_mission(db, org, n_drones: int = 2, duration_s: int = 120, gap: tuple[int, int] | None = (40, 50), with_detections: int = 3,
                 name: str = "Replay test mission") -> tuple[Mission, list[Drone]]:
    m = Mission(organization_id=org.id, name=name, mission_type="SAR", status="completed", execution_mode="simulation",
                aoi_geometry=geojson_to_geography(square(LAT0, LON0, 150)), start_time=T0, end_time=T0 + timedelta(seconds=duration_s),
                config={"flight": {"altitude_m": 40}, "sensors": {"primary": "camera"}})
    db.add(m)
    db.commit()
    db.add_all([MissionStateHistory(mission_id=m.id, previous_state="armed", new_state="active", created_at=T0),
                MissionStateHistory(mission_id=m.id, previous_state="active", new_state="completed", created_at=T0 + timedelta(seconds=duration_s))])
    drones = [make_drone(db, org, f"SIM-{i + 1:02d}") for i in range(n_drones)]
    for k, d in enumerate(drones):
        for s in range(duration_s + 1):
            if gap and gap[0] < s < gap[1] and k == 0:
                continue  # telemetry gap on the first drone
            alt = 0.0 if s < 5 or s > duration_s - 5 else 40.0
            db.add(DroneTelemetry(timestamp=T0 + timedelta(seconds=s), drone_id=d.id, lat=LAT0 - 0.001 + s * 0.00001, lon=LON0 - 0.001 + k * 0.0005,
                                  alt=alt, speed=0 if alt == 0 else 8.0, heading=0.0, soc=max(5.0, 95 - s * 0.6), rssi=-60, link_type="wifi"))
        db.add(FlightEvent(organization_id=org.id, mission_id=m.id, drone_id=d.id, occurred_at=T0 + timedelta(seconds=60), kind="geofence_breach",
                           severity="warning", source="simulation", message="Exclusion zone entered", response_status="grace_period"))
    for j in range(with_detections):
        db.add(Detection(organization_id=org.id, event_id=f"evt-{uuid.uuid4().hex}", drone_id=drones[0].id, mission_id=m.id, provider="onnx:yolov8n",
                         label="person", confidence=round(0.8 - (j % 7) * 0.1, 2), bbox={"x": 0.1, "y": 0.1, "w": 0.2, "h": 0.3}, latitude=LAT0, longitude=LON0,
                         inferred_at=T0 + timedelta(seconds=20 + j * 10), details={"model": "yolov8n"}))
    db.commit()
    return m, drones


def add_exclusion(db, org, lat: float, lon: float, half_m: float = 30, kind: str = "exclusion", alt_max: float = 120) -> Geofence:
    g = Geofence(organization_id=org.id, name=f"{kind}-{uuid.uuid4().hex[:4]}", type=kind, geometry=geojson_to_geography(square(lat, lon, half_m)),
                 altitude_min=0, altitude_max=alt_max, active=True)
    db.add(g)
    db.commit()
    return g


@contextlib.contextmanager
def _same_session(db):
    yield db


def session_factory_for(db):
    """A session factory that hands jobs the test's transaction-bound session."""
    return lambda: _same_session(db)
