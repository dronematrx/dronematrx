"""Database for the CI end-to-end suite (Sprint 10.1).

    python scripts/seed_e2e.py            # migrate + seed the DATABASE_URL database

1. ``alembic upgrade head`` (the same migrations production runs).
2. ``scripts/seed.py`` (organization, one user per role, demo fleet, geofences, planned missions).
3. A recorded, *simulated* survey in the last 3 days so the analytics charts have data:
   two simulated drones with 1 Hz telemetry, a completed mission with an AOI, an aborted
   mission, detections with operator review states and geofence / battery flight events.
   Everything here is labelled simulated; none of it is hardware evidence.

Idempotent: if the recorded survey exists, step 3 is skipped.
"""
from __future__ import annotations

import math
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app.core.geo import geojson_to_geography, point_to_geojson  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.models import Detection, Drone, DroneTelemetry, Mission, MissionStateHistory, Organization  # noqa: E402
from app.models.sprint7_8 import FlightEvent  # noqa: E402

SURVEY = "E2E Recorded Survey (simulated)"
LAT0, LON0 = 23.2400, 72.6500


def _square(lat: float, lon: float, half_m: float) -> dict:
    dlat = half_m / 111_320
    dlon = half_m / (111_320 * math.cos(math.radians(lat)))
    ring = [[lon - dlon, lat - dlat], [lon + dlon, lat - dlat], [lon + dlon, lat + dlat], [lon - dlon, lat + dlat], [lon - dlon, lat - dlat]]
    return {"type": "Polygon", "coordinates": [ring]}


def migrate() -> None:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "alembic"))
    command.upgrade(cfg, "head")


def seed_recorded(db, org: Organization) -> None:
    if db.execute(select(Mission).where(Mission.organization_id == org.id, Mission.name == SURVEY)).scalar_one_or_none():
        print("recorded survey already present")
        return
    t0 = (datetime.now(timezone.utc) - timedelta(days=2)).replace(minute=0, second=0, microsecond=0)
    duration = 300
    m = Mission(organization_id=org.id, name=SURVEY, mission_type="SURVEY", status="completed", execution_mode="simulation",
                aoi_geometry=geojson_to_geography(_square(LAT0, LON0, 250)), start_time=t0, end_time=t0 + timedelta(seconds=duration),
                config={"flight": {"altitude_m": 40}, "sensors": {"primary": "camera"}})
    aborted = Mission(organization_id=org.id, name="E2E Aborted Run (simulated)", mission_type="SAR", status="aborted", execution_mode="simulation",
                      start_time=t0 + timedelta(hours=3), end_time=t0 + timedelta(hours=3, minutes=4))
    db.add_all([m, aborted])
    db.commit()
    db.add_all([MissionStateHistory(mission_id=m.id, previous_state="armed", new_state="active", created_at=t0),
                MissionStateHistory(mission_id=m.id, previous_state="active", new_state="completed", created_at=t0 + timedelta(seconds=duration))])
    drones = []
    for i in range(2):
        d = Drone(organization_id=org.id, name=f"E2E-SIM-{i + 1:02d}", uin=f"E2E-SIM-{uuid.uuid4().hex[:6]}", model="x500", firmware="PX4 v1.15 (SITL)",
                  status="online", battery=88, simulated=True, hardware=False, altitude=0,
                  location=geojson_to_geography(point_to_geojson(LON0, LAT0)), max_speed=12, endurance_minutes=25)
        db.add(d)
        drones.append(d)
    db.commit()
    for k, d in enumerate(drones):
        for s in range(duration + 1):
            alt = 0.0 if s < 10 or s > duration - 10 else 40.0
            db.add(DroneTelemetry(timestamp=t0 + timedelta(seconds=s), drone_id=d.id, lat=LAT0 - 0.002 + s * 0.000013, lon=LON0 - 0.002 + k * 0.001,
                                  alt=alt, speed=0 if alt == 0 else 8.0, heading=0.0, soc=max(5.0, 96 - s * 0.12), rssi=-60, link_type="wifi"))
    reviews = ["accepted", "accepted", "accepted", "rejected", "pending", "pending"]
    for j, rv in enumerate(reviews):
        db.add(Detection(organization_id=org.id, event_id=f"e2e-{uuid.uuid4().hex}", drone_id=drones[j % 2].id, mission_id=m.id, provider="onnx:yolov8n",
                         label="person" if j % 3 else "vehicle", confidence=round(0.9 - j * 0.08, 2), bbox={"x": 0.1, "y": 0.1, "w": 0.2, "h": 0.3},
                         latitude=LAT0, longitude=LON0, inferred_at=t0 + timedelta(seconds=30 + j * 20), review_status=rv, details={"model": "yolov8n"}))
    db.add_all([
        FlightEvent(organization_id=org.id, mission_id=m.id, drone_id=drones[0].id, occurred_at=t0 + timedelta(seconds=120), kind="geofence_breach",
                    severity="warning", source="simulation", message="Exclusion zone entered (simulated)", response_status="grace_period"),
        FlightEvent(organization_id=org.id, mission_id=m.id, drone_id=drones[1].id, occurred_at=t0 + timedelta(seconds=240), kind="battery_low",
                    severity="warning", source="simulation", message="Battery below 30 % (simulated)"),
        FlightEvent(organization_id=org.id, mission_id=aborted.id, occurred_at=t0 + timedelta(hours=3, minutes=3), kind="safety_command",
                    severity="critical", source="simulation", message="RTL commanded after link loss (simulated)"),
    ])
    db.commit()
    print(f"recorded survey seeded: mission {m.id}, {2 * (duration + 1)} telemetry rows, {len(reviews)} detections")


def main() -> None:
    migrate()
    import seed  # scripts/seed.py (same directory)
    seed.main()
    with SessionLocal() as db:
        org = db.execute(select(Organization).where(Organization.slug == seed.ORG_SLUG)).scalar_one()
        seed_recorded(db, org)


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    main()
