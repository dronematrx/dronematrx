"""Persistent runtime safety log (`flight_events`) + live UI broadcast.

Used by the geofence monitor, recovery policies and perception pipeline.
Replay and reports read it alongside mission_state_history, drone_commands,
detections and simulation_events.
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.core.logging import log_event
from app.models.drone import Drone
from app.models.sprint7_8 import FlightEvent

logger = logging.getLogger("dronematrx.flight_events")


def drone_source(drone: Drone | None) -> str:
    """simulation | hardware | demo — real and simulated records never mix."""
    if drone is None:
        return "system"
    if drone.hardware:
        return "hardware"
    if drone.simulated:
        return "simulation"
    return "demo"


def view(e: FlightEvent) -> dict[str, Any]:
    return {
        "id": str(e.id), "kind": e.kind, "severity": e.severity, "source": e.source, "message": e.message,
        "occurred_at": e.occurred_at.isoformat(), "mission_id": str(e.mission_id) if e.mission_id else None,
        "drone_id": str(e.drone_id) if e.drone_id else None, "geofence_id": str(e.geofence_id) if e.geofence_id else None,
        "latitude": e.latitude, "longitude": e.longitude, "altitude": e.altitude, "response_status": e.response_status,
        "details": e.details or {},
    }


def record(db: Session, organization_id: uuid.UUID, kind: str, message: str, *, severity: str = "info", drone: Drone | None = None,
           source: str | None = None, mission_id: uuid.UUID | None = None, geofence_id: uuid.UUID | None = None,
           lat: float | None = None, lon: float | None = None, alt: float | None = None, response_status: str | None = None,
           details: dict | None = None, occurred_at: datetime | None = None, commit: bool = True) -> FlightEvent:
    e = FlightEvent(organization_id=organization_id, kind=kind, message=message, severity=severity,
                    source=source or drone_source(drone), drone_id=drone.id if drone else None, mission_id=mission_id,
                    geofence_id=geofence_id, latitude=lat, longitude=lon, altitude=alt, response_status=response_status,
                    details=details or {}, occurred_at=occurred_at or datetime.now(timezone.utc))
    db.add(e)
    db.flush()
    try:  # same transaction: the notification exists exactly when the event does
        from app.services import notifications
        with db.begin_nested():
            notifications.from_flight_event(db, e)
    except Exception:  # noqa: BLE001 - a notification problem must never lose a safety event
        logger.exception("notification for flight event %s failed", e.id)
    if commit:
        db.commit()
    log_event(logger, "flight_event", logging.WARNING if severity != "info" else logging.INFO, kind=kind,
              drone_id=e.drone_id, mission_id=mission_id, status=response_status)
    return e
