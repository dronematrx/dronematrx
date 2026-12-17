"""Projection of what the platform already records onto the public event stream.

Nothing is stored here and no service has to know about the stream. Events come
from two existing places:

* rows the services write (missions, mission_state_history, flight_events,
  simulation_events): picked up when they are flushed, announced after the
  transaction commits;
* messages the services already broadcast to the web app (detections and
  drone alerts): tapped in ConnectionManager.

drone.connected / drone.disconnected are derived by the stream hub from telemetry.
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import event
from sqlalchemy.orm import Session

from app.db.after_commit import after_commit
from app.models.mission import Mission
from app.models.mission_planning import MissionStateHistory
from app.models.simulation import SimulationEvent, SimulationSession
from app.models.sprint7_8 import FlightEvent

logger = logging.getLogger("dronematrx.public_events")

# The public contract: every event name that can appear on the stream.
EVENT_NAMES: dict[str, str] = {
    "mission.created": "A mission was created",
    "mission.status_changed": "The mission moved to planning, validating or armed",
    "mission.started": "The mission became active",
    "mission.paused": "A running mission was paused",
    "mission.resumed": "A paused mission continued",
    "mission.completed": "The mission finished",
    "mission.cancelled": "A user or an API key aborted the mission",
    "mission.failed": "The platform aborted the mission (for example, every drone was lost)",
    "drone.connected": "Telemetry of a drone came back after a gap",
    "drone.disconnected": "No telemetry for longer than the stale limit (5 s by default)",
    "drone.alert": "Any other safety or operational alert of a drone",
    "battery.warning": "A drone reached its low-battery threshold",
    "geofence.violation": "A drone left its inclusion zone or entered a forbidden one",
    "geofence.response": "What the platform did about a violation",
    "geofence.cleared": "The drone is back inside the permitted area",
    "detection.created": "A perception model reported an object",
}
SEVERITIES = ("info", "warning", "critical")

_FLIGHT = {
    "battery_low": "battery.warning", "low_battery": "battery.warning",
    "geofence_breach": "geofence.violation", "geofence_response": "geofence.response", "geofence_breach_cleared": "geofence.cleared",
    "mission_paused": "mission.paused", "mission_resumed": "mission.resumed",
}
_NOT_AN_ALERT = {"operator_note"}
_SIM = {"paused": "mission.paused", "resumed": "mission.resumed", "battery_low": "battery.warning",
        "process_crashed": "drone.alert", "drone_unavailable": "drone.alert", "collision": "drone.alert", "simulator_failed": "drone.alert"}


def iso(d: datetime | None) -> str | None:
    if d is None:
        return None
    if d.tzinfo is None:  # naive columns hold UTC
        d = d.replace(tzinfo=timezone.utc)
    return d.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def make(name: str, *, occurred_at: datetime | None = None, mission_id: Any = None, drone_id: Any = None, severity: str = "info",
         message: str = "", source: str | None = None, data: dict | None = None, event_id: str | None = None) -> dict:
    assert name in EVENT_NAMES, name
    return {"event": name, "id": event_id or str(uuid.uuid4()), "occurred_at": iso(occurred_at or datetime.now(timezone.utc)),
            "mission_id": str(mission_id) if mission_id else None, "drone_id": str(drone_id) if drone_id else None,
            "severity": severity, "message": message, "source": source, "data": data or {}}


def from_mission(m: Mission) -> dict:
    return make("mission.created", occurred_at=m.created_at, mission_id=m.id, message=f"Mission created: {m.name}", event_id=str(m.id),
                data={"name": m.name, "mission_type": m.mission_type, "execution_mode": m.execution_mode, "status": m.status})


def from_transition(h: MissionStateHistory, mission: Mission | None) -> dict:
    if h.new_state == "active":
        name, sev = "mission.started", "info"
    elif h.new_state == "completed":
        name, sev = "mission.completed", "info"
    elif h.new_state == "aborted":  # a person (or their key) aborts; the platform aborts without a user
        name, sev = ("mission.cancelled", "warning") if h.user_id else ("mission.failed", "critical")
    else:
        name, sev = "mission.status_changed", "info"
    label = mission.name if mission is not None else str(h.mission_id)
    return make(name, occurred_at=h.created_at, mission_id=h.mission_id, severity=sev, event_id=str(h.id),
                message=f"{label}: {h.previous_state} -> {h.new_state}",
                data={"previous_status": h.previous_state, "status": h.new_state, "reason": h.reason})


def from_flight_event(e: FlightEvent) -> dict | None:
    if e.kind in _NOT_AN_ALERT:
        return None
    return make(_FLIGHT.get(e.kind, "drone.alert"), occurred_at=e.occurred_at, mission_id=e.mission_id, drone_id=e.drone_id,
                severity=e.severity, message=e.message, source=e.source, event_id=str(e.id),
                data={"kind": e.kind, "geofence_id": str(e.geofence_id) if e.geofence_id else None, "latitude": e.latitude,
                      "longitude": e.longitude, "altitude": e.altitude, "response_status": e.response_status})


def from_simulation_event(e: SimulationEvent, mission_id: uuid.UUID) -> dict | None:
    name = _SIM.get(e.event_type)
    if name is None:
        return None
    return make(name, occurred_at=e.created_at, mission_id=mission_id, drone_id=e.drone_id, source="simulation", event_id=str(e.id),
                severity="info" if name.startswith("mission.") else "warning", message=e.response or e.event_type.replace("_", " "),
                data={"kind": e.event_type, "simulation_id": str(e.session_id)})


def from_broadcast(payload: dict) -> dict | None:
    """Messages that services already send to the web app and that have no row of the kinds above."""
    kind, d = payload.get("type"), payload.get("data") or {}
    if kind == "detection":
        return make("detection.created", occurred_at=datetime.fromisoformat(d["inferred_at"]), mission_id=d.get("mission_id"),
                    drone_id=d.get("drone_id"), event_id=d["id"], source="test_fixture" if d.get("test_fixture") else d.get("provider"),
                    message=f"{d.get('label')} ({float(d.get('confidence') or 0):.0%})",
                    data={k: d.get(k) for k in ("label", "confidence", "latitude", "longitude", "provider", "has_thumbnail", "test_fixture")}
                    | {"detection_id": d["id"]})
    if kind == "drone_alert":
        drone_id = d.get("drone_id") or (d.get("drones") or [None])[0]
        what = str(d.get("kind") or d.get("type") or "alert")
        return make("drone.alert", drone_id=drone_id, severity="warning", source=str(d.get("type") or "system"),
                    message=what.replace("_", " "), data={"kind": what, "drone_ids": d.get("drones") or ([drone_id] if drone_id else [])})
    return None


# ------------------------------------------------------------- database hooks

_NEW = "dmx_public_new"
_WATCHED = (Mission, MissionStateHistory, FlightEvent, SimulationEvent)


@event.listens_for(Session, "after_flush")
def _collect(session: Session, _ctx) -> None:
    found = [o for o in session.new if isinstance(o, _WATCHED)]
    if found:
        session.info.setdefault(_NEW, []).extend(found)


@event.listens_for(Session, "after_flush_postexec")
def _project(session: Session, _ctx) -> None:
    for obj in session.info.pop(_NEW, None) or ():
        try:
            with session.no_autoflush:
                org_id, ev = _event_for(session, obj)
            if ev is not None:
                after_commit(session, lambda o=str(org_id), e=ev: _publish(o, e))
        except Exception:  # noqa: BLE001 - the stream must never break the write that feeds it
            logger.exception("could not project %s", type(obj).__name__)


def _event_for(session: Session, obj: Any) -> tuple[Any, dict | None]:
    if isinstance(obj, Mission):
        return obj.organization_id, from_mission(obj)
    if isinstance(obj, MissionStateHistory):
        m = session.get(Mission, obj.mission_id)
        return (m.organization_id if m else None), (from_transition(obj, m) if m else None)
    if isinstance(obj, FlightEvent):
        return obj.organization_id, from_flight_event(obj)
    if obj.event_type not in _SIM:
        return None, None
    s = session.get(SimulationSession, obj.session_id)
    return (s.organization_id if s else None), (from_simulation_event(obj, s.mission_id) if s else None)


def _publish(org_id: str, ev: dict) -> None:
    from app.websocket.public_stream import hub
    hub.publish_event_soon(org_id, ev)
