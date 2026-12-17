"""Public mission endpoints. Thin: every rule (state machine, planning, launch
checks, commands) lives in the services the web app uses too."""
from __future__ import annotations

import asyncio
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1.deps import Principal, Require, client_ip
from app.api.v1.errors import PublicError, scrub
from app.api.v1.schemas import (
    ActionOut, CommandResult, Item, MissionConfigIn, MissionCreateIn, MissionDetailOut, MissionEventOut, MissionOut, MissionStatus, MissionStatusOut,
    MissionType, MissionUpdateIn, Page, Paging, PlanOut, ReasonIn, StartIn, check_range, errors, order_by, paginate, to_utc,
)
from app.core.geo import geography_to_geojson
from app.db.session import get_db
from app.models.drone import Drone
from app.models.mission import Mission
from app.models.mission_control import Detection
from app.models.mission_planning import MissionPlan, MissionStateHistory, MissionTask, TaskAssignment
from app.models.simulation import TERMINAL_SESSION_STATES, SimulationEvent, SimulationSession
from app.models.sprint7_8 import FlightEvent
from app.repositories.audit_repository import AuditRepository
from app.schemas.mission import MissionCreate
from app.schemas.mission_planning import REQUIRED_STEPS
from app.services import flight_events, plugins, public_events
from app.services.mission_control import fleet as fleetsvc
from app.services.mission_control.commands import CommandError
from app.services.mission_control.detections import view as detection_view
from app.services.mission_planning_service import MissionPlanningService
from app.services.mission_service import MissionService
from app.services.mission_state_service import EDITABLE_STATES, TERMINAL_STATES, InvalidTransitionError, MissionStateService
from app.services.simulation.orchestrator import SimulationError, SimulationOrchestrator, SimulationService

router = APIRouter(prefix="/missions", tags=["Missions"])
can_view, can_manage = Require("missions.view"), Require("missions.manage")
can_control = Require("missions.manage", sensitive=True)

STEP_NAMES = {1: "template", 2: "area", 3: "flight", 4: "drones", 5: "constraints"}
PAUSED_MODES = ("HOLD", "LOITER", "BRAKE")
SORT = {"created_at": Mission.created_at, "updated_at": Mission.updated_at, "name": Mission.name, "status": Mission.status,
        "started_at": Mission.start_time}


# ------------------------------------------------------------------ helpers

def _get(db: Session, p: Principal, mission_id: uuid.UUID) -> Mission:
    return MissionService(db).get_mission(mission_id, p.organization_id)


def _out(m: Mission) -> dict:
    return {"id": m.id, "fleet_id": m.organization_id, "name": m.name, "mission_type": m.mission_type, "execution_mode": m.execution_mode,
            "template": m.template, "status": m.status, "created_at": m.created_at, "updated_at": m.updated_at, "started_at": m.start_time,
            "ended_at": m.end_time}


def _detail(db: Session, m: Mission) -> MissionDetailOut:
    cfg = m.config or {}
    return MissionDetailOut(**_out(m), area=geography_to_geojson(m.aoi_geometry), area_sq_m=MissionService(db).area_sq_meters(m),
                            configuration={k: cfg[k] for k in ("flight", "sensors", "constraints") if k in cfg},
                            missing_steps=[STEP_NAMES[s] for s in MissionPlanningService(db).missing_steps(m)])


def _audit(db: Session, p: Principal, request: Request, action: str, m: Mission, **meta: Any) -> None:
    AuditRepository(db).record(p.user.id, action, "mission", str(m.id), client_ip(request), {"via": "public_api", **meta})


def _fill_defaults(db: Session, p: Principal, m: Mission, steps: tuple[int, ...], ip: str | None) -> None:
    planning = MissionPlanningService(db)
    for step in steps:
        if step not in planning.completed_steps(m):
            planning.save_step(m, step, ((m.config or {}).get("flight") or {}) if step == 3 else {}, p.user, ip)


def _apply(db: Session, p: Principal, m: Mission, body: MissionConfigIn, ip: str | None) -> None:
    """Save the given sections through the mission wizard's own validation, in its order."""
    planning = MissionPlanningService(db)
    if body.template is not None:
        planning.save_step(m, 1, {"template": body.template}, p.user, ip)
    if body.area is not None:
        planning.save_step(m, 2, {"source": "drawn", "geometry": body.area.model_dump()}, p.user, ip)
    if body.flight is not None:
        # only what was sent changes; the rest keeps the saved (or template) value
        saved = (m.config or {}).get("flight") or {}
        planning.save_step(m, 3, {**saved, **body.flight.model_dump(mode="json", exclude_unset=True)}, p.user, ip)
    if body.drones is not None:
        sel = body.drones
        if (sel.drone_ids is None) == (sel.simulated_count is None):
            raise PublicError(422, "VALIDATION_ERROR", "Give either drones.drone_ids or drones.simulated_count")
        if sel.simulated_count is not None:
            SimulationService(db).stage_fleet(m, p.user, sel.simulated_count, ip)
        else:
            _fill_defaults(db, p, m, (3,), ip)
            sensors = sel.required_sensors or (m.config or {}).get("sensors", {}).get("required_sensors") or ["camera"]
            planning.save_step(m, 4, {"required_sensors": sensors, "drone_ids": [str(d) for d in sel.drone_ids]}, p.user, ip)
    if body.constraints is not None:
        saved = (m.config or {}).get("constraints") or {}
        planning.save_step(m, 5, {**saved, **body.constraints.model_dump(mode="json", exclude_unset=True)}, p.user, ip)


def _assigned(db: Session, m: Mission) -> list[Drone]:
    ids = [uuid.UUID(d) for d in (m.config or {}).get("sensors", {}).get("drone_ids", [])]
    if not ids:
        return []
    return list(db.execute(select(Drone).where(Drone.id.in_(ids), Drone.organization_id == m.organization_id).order_by(Drone.name)).scalars())


def _no_real_aircraft(drones: list[Drone]) -> None:
    """A person must authorize every flight of a real aircraft, in the app, next to it."""
    real = [d.name for d in drones if d.hardware]
    if real:
        raise PublicError(409, "HUMAN_APPROVAL_REQUIRED", "This mission uses real aircraft. They are only commanded from Mission Control, "
                          "by a person who has given the flight permission", {"drones": real})


def _session(db: Session, m: Mission) -> SimulationSession | None:
    if m.execution_mode != "simulation":
        return None
    return db.execute(select(SimulationSession).where(SimulationSession.mission_id == m.id)
                      .order_by(SimulationSession.created_at.desc()).limit(1)).scalar_one_or_none()


def _execution(m: Mission, sess: SimulationSession | None, live: dict[str, Any], drones: list[Drone]) -> str:
    if m.status in TERMINAL_STATES:
        return "failed" if sess is not None and sess.state == "failed" else "finished"
    if m.execution_mode == "simulation":
        if sess is None:
            return "not_started"
        return {"created": "starting", "world_generating": "starting", "world_ready": "starting", "starting": "starting", "running": "running",
                "paused": "paused", "failed": "failed"}.get(sess.state, "not_started")
    if m.status != "active":
        return "not_started"
    modes = [live[str(d.id)].flight_mode for d in drones if str(d.id) in live]
    return "paused" if modes and all(x in PAUSED_MODES for x in modes) else "running"


def _action(db: Session, request: Request, m: Mission, commands: list[CommandResult] | None = None) -> Item[ActionOut]:
    db.refresh(m)
    sess = _session(db, m)
    if sess is not None:
        db.refresh(sess)
    live = fleetsvc.latest_telemetry(getattr(request.app.state, "runtime", None))
    return Item(data=ActionOut(mission_id=m.id, status=m.status, execution_state=_execution(m, sess, live, _assigned(db, m)),
                               simulation_id=sess.id if sess else None, commands=commands or []))


def _orchestrator() -> SimulationOrchestrator:
    if SimulationOrchestrator.instance is None:
        raise PublicError(503, "UNAVAILABLE", "Simulation is not running")
    return SimulationOrchestrator.instance


def _command_all(db: Session, request: Request, p: Principal, drones: list[Drone], command: str) -> list[CommandResult]:
    """The same command service, checks and history as Mission Control, one drone at a time."""
    svc, out = request.app.state.mc.commands, []
    for d in drones:
        ok, why = False, None
        try:
            mode = svc.resolve(db, d, p.user)[1]
            r = svc.execute(p.user, d.id, command, {}, mode, None, time.perf_counter())
            ok, why = r["state"] in ("accepted", "dispatched", "confirmed"), r.get("failure_reason")
        except CommandError as exc:
            why = exc.message
        out.append(CommandResult(drone_id=d.id, drone_name=d.name, command=command, accepted=ok, message=scrub(why) if why else None))
    return out


# ------------------------------------------------------------------- CRUD

@router.post("", status_code=201, response_model=Item[MissionDetailOut], responses=errors(409), summary="Create a mission")
def create_mission(body: MissionCreateIn, request: Request, response: Response, p: Principal = Depends(can_manage), db: Session = Depends(get_db)):
    """Creates a draft. Any configuration section can be sent now or later with PATCH.

    Sections build on each other in this order: `template`, `area`, `flight`, `drones`, `constraints`.
    If a section is refused, the mission is not created."""
    svc = MissionService(db)
    m = svc.create_mission(p.organization_id, p.user.id, MissionCreate(name=body.name, mission_type=body.mission_type or "OTHER",
                                                                      execution_mode=body.execution_mode))
    mission_id = m.id
    try:
        _apply(db, p, m, body, client_ip(request))
        if body.mission_type and m.mission_type != body.mission_type:  # an explicit type wins over the template's
            m.mission_type = body.mission_type
            db.commit()
    except Exception:
        db.rollback()
        svc.delete_mission(mission_id, p.organization_id)
        raise
    _audit(db, p, request, "mission_created", m, name=m.name)
    response.headers["Location"] = f"/api/v1/missions/{m.id}"
    return Item(data=_detail(db, m))


@router.get("", response_model=Page[MissionOut], responses=errors(), summary="List missions")
def list_missions(
    paging: Paging = Depends(), p: Principal = Depends(can_view), db: Session = Depends(get_db),
    status: list[MissionStatus] | None = Query(None, description="Repeat the parameter for several values"),
    mission_type: MissionType | None = None, execution_mode: Literal["live", "simulation"] | None = None,
    created_after: datetime | None = None, created_before: datetime | None = None,
    q: str | None = Query(None, min_length=1, max_length=100, description="Text in the name"),
    sort: str = Query("-created_at", max_length=100, description="`created_at`, `updated_at`, `started_at`, `name`, `status`; `-` for descending"),
):
    check_range(created_after, created_before, ("created_after", "created_before"))
    stmt = select(Mission).where(Mission.organization_id == p.organization_id)
    if status:
        stmt = stmt.where(Mission.status.in_(status))
    if mission_type:
        stmt = stmt.where(Mission.mission_type == mission_type)
    if execution_mode:
        stmt = stmt.where(Mission.execution_mode == execution_mode)
    if created_after:
        stmt = stmt.where(Mission.created_at >= to_utc(created_after).replace(tzinfo=None))
    if created_before:
        stmt = stmt.where(Mission.created_at < to_utc(created_before).replace(tzinfo=None))
    if q:
        stmt = stmt.where(Mission.name.icontains(q, autoescape=True))
    rows, total = paginate(db, stmt.order_by(*order_by(sort, SORT, Mission.id)), paging)
    return Page(data=[MissionOut(**_out(m)) for (m,) in rows], pagination=paging.meta(total))


@router.get("/{mission_id}", response_model=Item[MissionDetailOut], responses=errors(404), summary="Get a mission")
def get_mission(mission_id: uuid.UUID, p: Principal = Depends(can_view), db: Session = Depends(get_db)):
    return Item(data=_detail(db, _get(db, p, mission_id)))


@router.patch("/{mission_id}", response_model=Item[MissionDetailOut], responses=errors(404, 409), summary="Update a mission's configuration")
def update_mission(mission_id: uuid.UUID, body: MissionUpdateIn, request: Request, p: Principal = Depends(can_manage), db: Session = Depends(get_db)):
    """Only the fields that are sent change. Possible until the mission is armed; after a change the mission has to be planned again."""
    m = _get(db, p, mission_id)
    if m.status not in EDITABLE_STATES:
        raise PublicError(409, "MISSION_LOCKED", f"The mission is {m.status}; its configuration can no longer be changed")
    _apply(db, p, m, body, client_ip(request))
    for f in ("name", "mission_type"):
        if getattr(body, f) is not None:
            setattr(m, f, getattr(body, f))
    db.commit()
    _audit(db, p, request, "mission_updated", m, fields=sorted(body.model_fields_set))
    db.refresh(m)
    return Item(data=_detail(db, m))


# -------------------------------------------------------------- lifecycle

@router.post("/{mission_id}/plan", response_model=Item[PlanOut], responses=errors(404, 409), summary="Plan and validate a mission")
def plan_mission(mission_id: uuid.UUID, request: Request, p: Principal = Depends(can_control), db: Session = Depends(get_db)):
    """Splits the area into tasks, assigns them to the drones and checks the result
    (no-fly zones, battery, altitude). `ready: true` means the mission can be started.
    Flight and constraint sections that were never sent are filled with their defaults."""
    m = _get(db, p, mission_id)
    planning, ip = MissionPlanningService(db), client_ip(request)
    if m.status not in EDITABLE_STATES:
        raise PublicError(409, "MISSION_LOCKED", f"The mission is {m.status} and cannot be planned again")
    missing = [s for s in planning.missing_steps(m) if s in (1, 2, 4)]
    if missing:
        names = [STEP_NAMES[s] for s in missing]
        raise PublicError(422, "MISSION_INCOMPLETE", "Configure these sections first: " + ", ".join(names), {"missing_steps": names})
    _fill_defaults(db, p, m, REQUIRED_STEPS, ip)
    report = planning.validate(m, p.user, transition=True, ip_address=ip)
    _audit(db, p, request, "mission_validated", m, passed=report["passed"], nfz_conflict=report["nfz_conflict"])
    plan = planning.current_plan(m)
    out = planning.plan_out(m, plan) if plan else None
    return Item(data=PlanOut(
        ready=report["passed"], status=m.status, algorithm=out.algorithm if out else None, task_count=out.task_count if out else 0,
        assigned_count=out.assigned_count if out else 0, coverage_pct=out.coverage_pct if out else None,
        estimated_duration_s=out.estimated_duration_s if out else None,
        assignments=[{"drone_id": b.drone_id, "drone_name": b.drone_name, "task_count": b.task_count, "distance_m": b.distance_m,
                      "duration_s": b.eta_seconds, "battery_end_pct": b.battery_end_pct} for b in (out.bundles if out else [])],
        checks=[{k: c[k] for k in ("code", "severity", "message")} for c in report["checks"]]))


def _prepare_simulation(db: Session, p: Principal, m: Mission, body: StartIn) -> uuid.UUID:
    """Session, world and preflight: the same steps the Simulation page performs."""
    if not plugins.is_enabled(db, p.organization_id, "px4_sim"):
        raise PublicError(409, "SIMULATION_DISABLED", "The simulation plugin is disabled for this organization")
    _orchestrator()
    svc, sess = SimulationService(db), _session(db, m)
    if sess is not None and sess.state not in ("created", "world_ready", *TERMINAL_SESSION_STATES):
        raise PublicError(409, "ALREADY_RUNNING", "The simulation of this mission is already running")
    if sess is None or sess.state in TERMINAL_SESSION_STATES:
        sess = svc.create_session(m, p.user, {"physics": body.physics, "altitude_layers": body.altitude_layers, "speed": 1.0})
    if sess.state == "created":
        try:
            svc.generate_world(sess)
        except SimulationError as exc:
            raise PublicError(409, "WORLD_GENERATION", "The simulation world could not be generated") from exc
    pre = svc.preflight(sess)
    if not pre["passed"]:
        failed = [{"code": c["code"], "message": scrub(c["message"])} for c in pre["checks"] if not c["passed"]]
        # Close the session: otherwise it would block every later attempt.
        sess.state, sess.error, sess.ended_at = "failed", {"stage": "preflight", "message": "Preflight failed"}, datetime.now(timezone.utc)
        db.commit()
        raise PublicError(409, "PREFLIGHT_FAILED", "The simulation preflight failed", failed)
    return sess.id


@router.post("/{mission_id}/start", status_code=202, response_model=Item[ActionOut], responses=errors(404, 409, 503), summary="Start a mission")
async def start_mission(mission_id: uuid.UUID, request: Request, body: StartIn | None = None, p: Principal = Depends(can_control),
                        db: Session = Depends(get_db)):
    """The mission must have been planned (`ready: true`). The checks run again before launch.

    * **Simulation missions** start in the background: follow `execution_state` in the
      mission status, or the `mission.started` event.
    * **Live missions** become `active`. A mission with real aircraft is refused with
      `HUMAN_APPROVAL_REQUIRED`: a person launches those from the app."""
    def prepare() -> uuid.UUID | None:
        m = _get(db, p, mission_id)
        if m.status in ("active", *TERMINAL_STATES):
            raise InvalidTransitionError(m.status, "active")
        if m.status not in ("validating", "armed") or not (m.validation_report or {}).get("passed"):
            raise PublicError(409, "MISSION_NOT_READY", "Plan the mission first: the plan endpoint must return ready: true")
        if m.execution_mode == "simulation":
            return _prepare_simulation(db, p, m, body or StartIn())
        _no_real_aircraft(_assigned(db, m))
        states = MissionStateService(db)
        if m.status == "validating":
            states.transition(m, "armed", p.user, "Started through the API", client_ip(request))
        states.transition(m, "active", p.user, "Started through the API", client_ip(request))
        return None

    session_id = await asyncio.to_thread(prepare)
    if session_id is not None:
        await _orchestrator().launch(session_id, p.user.id)

    def finish() -> Item[ActionOut]:
        m = _get(db, p, mission_id)
        _audit(db, p, request, "mission_started", m, simulation_id=str(session_id) if session_id else None)
        return _action(db, request, m)
    return await asyncio.to_thread(finish)


async def _pause(request: Request, p: Principal, db: Session, mission_id: uuid.UUID, paused: bool, reason: str | None) -> Item[ActionOut]:
    verb, command = ("paused", "HOLD") if paused else ("resumed", "RESUME")

    def check() -> tuple[uuid.UUID | None, list[Drone]]:
        m = _get(db, p, mission_id)
        if m.status != "active":
            raise PublicError(409, "INVALID_STATE", f"Only an active mission can be {verb}; this one is {m.status}")
        if m.execution_mode != "simulation":
            drones = _assigned(db, m)
            _no_real_aircraft(drones)
            return None, drones
        sess, want = _session(db, m), "running" if paused else "paused"
        if sess is None or sess.state != want:
            raise PublicError(409, "INVALID_STATE", f"The simulation is {sess.state if sess else 'not started'}, not {want}")
        return sess.id, []

    session_id, drones = await asyncio.to_thread(check)
    if session_id is not None:
        await _orchestrator().pause(session_id, paused)  # records the paused / resumed event itself

    def act() -> Item[ActionOut]:
        m, results = _get(db, p, mission_id), []
        if session_id is None:
            results = _command_all(db, request, p, drones, command)
            if not any(r.accepted for r in results):
                raise PublicError(409, "NO_DRONE_RESPONDED", f"No drone accepted {command}", [r.model_dump(mode="json") for r in results])
            flight_events.record(db, m.organization_id, f"mission_{verb}", f"Mission {verb} through the API" + (f": {reason}" if reason else ""),
                                 source="operator", mission_id=m.id, details={"accepted": sum(r.accepted for r in results), "drones": len(results)})
        _audit(db, p, request, f"mission_{verb}", m, reason=reason)
        return _action(db, request, m, results)
    return await asyncio.to_thread(act)


@router.post("/{mission_id}/pause", response_model=Item[ActionOut], responses=errors(404, 409, 503), summary="Pause a mission")
async def pause_mission(mission_id: uuid.UUID, request: Request, body: ReasonIn | None = None, p: Principal = Depends(can_control),
                        db: Session = Depends(get_db)):
    """Simulation: the whole simulated world stops. Live: every assigned drone that is flying is told to hold its position.
    `status` stays `active`; `execution_state` becomes `paused` once telemetry confirms it."""
    return await _pause(request, p, db, mission_id, True, body.reason if body else None)


@router.post("/{mission_id}/resume", response_model=Item[ActionOut], responses=errors(404, 409, 503), summary="Resume a paused mission")
async def resume_mission(mission_id: uuid.UUID, request: Request, body: ReasonIn | None = None, p: Principal = Depends(can_control),
                         db: Session = Depends(get_db)):
    """Continues where the mission was paused."""
    return await _pause(request, p, db, mission_id, False, body.reason if body else None)


@router.post("/{mission_id}/cancel", response_model=Item[ActionOut], responses=errors(404, 409, 503), summary="Cancel a mission")
async def cancel_mission(mission_id: uuid.UUID, request: Request, body: ReasonIn | None = None, p: Principal = Depends(can_control),
                         db: Session = Depends(get_db)):
    """Final: the mission becomes `aborted` and cannot be started again. A running simulation is stopped;
    drones of an active live mission are told to return to launch."""
    reason = (body.reason if body else None) or "Cancelled through the API"

    def check() -> tuple[uuid.UUID | None, list[Drone]]:
        m = _get(db, p, mission_id)
        if m.status in TERMINAL_STATES:
            raise InvalidTransitionError(m.status, "aborted")
        if m.execution_mode != "simulation":
            drones = _assigned(db, m) if m.status == "active" else []
            _no_real_aircraft(drones)
            return None, drones
        sess = _session(db, m)
        return (sess.id if sess is not None and sess.state not in TERMINAL_SESSION_STATES else None), []

    session_id, drones = await asyncio.to_thread(check)
    if session_id is not None:
        await _orchestrator().finish(session_id, "aborted", reason, p.user.id)

    def act() -> Item[ActionOut]:
        m = _get(db, p, mission_id)
        db.refresh(m)
        if m.status not in TERMINAL_STATES:
            MissionStateService(db).transition(m, "aborted", p.user, reason, client_ip(request))
        results = _command_all(db, request, p, drones, "RTL")
        _audit(db, p, request, "mission_cancelled", m, reason=reason)
        return _action(db, request, m, results)
    return await asyncio.to_thread(act)


# ----------------------------------------------------------- status, events

@router.get("/{mission_id}/status", response_model=Item[MissionStatusOut], responses=errors(404), summary="Get a mission's live status")
def mission_status(mission_id: uuid.UUID, request: Request, p: Principal = Depends(can_view), db: Session = Depends(get_db)):
    """What the mission is doing now, with the progress of every assigned drone."""
    m = _get(db, p, mission_id)
    runtime = getattr(request.app.state, "runtime", None)
    live, recv, now = fleetsvc.latest_telemetry(runtime), fleetsvc.received_times(runtime), fleetsvc.now_utc()
    drones, sess = _assigned(db, m), _session(db, m)
    rows = db.execute(select(TaskAssignment.drone_id, MissionTask.task_key, MissionTask.status)
                      .join(MissionPlan, TaskAssignment.plan_id == MissionPlan.id).join(MissionTask, TaskAssignment.task_id == MissionTask.id)
                      .where(MissionPlan.mission_id == m.id, MissionPlan.is_current.is_(True)).order_by(TaskAssignment.assignment_order)).all()
    run = SimulationOrchestrator.instance.runs.get(sess.id) if sess is not None and SimulationOrchestrator.instance else None
    done = {k for _, k, s in rows if s == "completed"} | ({k for k, t in run.tasks.items() if t["status"] == "completed"} if run else set())
    out = []
    for d in drones:
        lv = live.get(str(d.id))
        mine = [k for did, k, _ in rows if did == d.id]
        left = [k for k in mine if k not in done]
        seen = fleetsvc.freshness_time(lv, recv.get(str(d.id))) or d.last_telemetry_at
        out.append({"drone_id": d.id, "name": d.name, "flight_mode": lv.flight_mode if lv else d.flight_mode, "battery": lv.battery if lv else d.battery,
                    "connection_status": fleetsvc.connection_state(seen, now)[0], "current_task": left[0] if left and m.status == "active" else None,
                    "tasks_done": len(mine) - len(left), "tasks_total": len(mine)})
    err = scrub(str((sess.error or {}).get("message") or "")) if sess is not None and sess.state == "failed" else None
    return Item(data=MissionStatusOut(mission_id=m.id, status=m.status, execution_state=_execution(m, sess, live, drones), error=err or None,
                                      simulation_id=sess.id if sess else None, started_at=m.start_time, ended_at=m.end_time, tasks_total=len(rows),
                                      tasks_completed=len(done & {k for _, k, _ in rows}), drones=out))


@router.get("/{mission_id}/events", response_model=Page[MissionEventOut], responses=errors(404), summary="List a mission's recorded events")
def mission_events(mission_id: uuid.UUID, after: datetime | None = Query(None, description="Only events after this time: use it to catch up after a reconnect"),
                   paging: Paging = Depends(), p: Principal = Depends(can_view), db: Session = Depends(get_db)):
    """Oldest first, in the same format as the WebSocket stream and with the same ids.
    `drone.connected`, `drone.disconnected` and collision-avoidance alerts exist only on the stream."""
    m = _get(db, p, mission_id)
    ev = [public_events.from_mission(m)]
    ev += [public_events.from_transition(h, m) for h in db.execute(select(MissionStateHistory).where(MissionStateHistory.mission_id == m.id)).scalars()]
    ev += [public_events.from_flight_event(e) for e in db.execute(select(FlightEvent).where(FlightEvent.mission_id == m.id)).scalars()]
    ev += [public_events.from_simulation_event(e, m.id) for e in db.execute(
        select(SimulationEvent).join(SimulationSession).where(SimulationSession.mission_id == m.id)).scalars()]
    ev += [public_events.from_broadcast({"type": "detection", "data": detection_view(d)})
           for d in db.execute(select(Detection).where(Detection.mission_id == m.id)).scalars()]
    rows = sorted((MissionEventOut(**e) for e in ev if e is not None), key=lambda e: (e.occurred_at, str(e.id)))
    if after is not None:
        rows = [e for e in rows if e.occurred_at > to_utc(after)]
    i = (paging.page - 1) * paging.page_size
    return Page(data=rows[i:i + paging.page_size], pagination=paging.meta(len(rows)))
