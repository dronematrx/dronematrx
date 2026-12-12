"""Assemble everything recorded for one mission onto one time axis.

Sources (nothing is duplicated, all are read in place):
    drone_telemetry       positions / battery (TimescaleDB hypertable)
    mission_state_history mission-state changes
    drone_commands        operator / system commands and their outcome
    flight_events         geofence, RTH, recovery, battery, link events
    simulation_events     simulator events (failure injection, ...)
    detections            inference events
    video_sources + DVR   recorded video segments (MediaMTX)
Derived (clearly marked `derived: true`): take-off / landing from altitude,
battery thresholds from SOC, telemetry gaps.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from geoalchemy2.shape import to_shape
from shapely.geometry import mapping
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models.drone import Drone
from app.models.geofence import Geofence
from app.models.mission import Mission
from app.models.mission_control import Detection, DroneCommand, VideoSource
from app.models.mission_planning import MissionStateHistory
from app.models.simulation import SimulationDroneInstance, SimulationEvent, SimulationSession
from app.models.sprint7_8 import FlightEvent
from app.models.task_bundle import TaskBundle
from app.models.telemetry import DroneTelemetry
from app.services.flight_events import drone_source, view as event_view
from app.services.replay.sync import GAP_S, gaps

PAD = timedelta(seconds=5)
TAKEOFF_ALT_M = 2.0
BATTERY_THRESHOLDS = (30.0, 20.0, 10.0)


class ReplayError(Exception):
    def __init__(self, code: str, message: str, status: int = 404):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


def _utc(d: datetime | None) -> datetime | None:
    if d is None:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def get_mission(db: Session, org_id: uuid.UUID, mission_id: uuid.UUID) -> Mission:
    m = db.get(Mission, mission_id)
    if m is None or m.organization_id != org_id:  # same 404 for "not yours" and "missing": no IDOR oracle
        raise ReplayError("MISSION_NOT_FOUND", "Mission not found")
    return m


def mission_drone_ids(db: Session, mission: Mission) -> set[uuid.UUID]:
    ids: set[uuid.UUID] = set()
    ids |= {d for d in db.execute(select(TaskBundle.drone_id).where(TaskBundle.mission_id == mission.id)).scalars() if d}
    ids |= set(db.execute(select(SimulationDroneInstance.drone_id).join(SimulationSession)
                          .where(SimulationSession.mission_id == mission.id)).scalars())
    ids |= {d for d in db.execute(select(Detection.drone_id).where(Detection.mission_id == mission.id)).scalars() if d}
    ids |= {d for d in db.execute(select(FlightEvent.drone_id).where(FlightEvent.mission_id == mission.id)).scalars() if d}
    return ids


def mission_window(db: Session, mission: Mission, drone_ids: set[uuid.UUID]) -> tuple[datetime, datetime] | None:
    hist = db.execute(select(MissionStateHistory).where(MissionStateHistory.mission_id == mission.id)
                      .order_by(MissionStateHistory.created_at)).scalars().all()
    start = _utc(mission.start_time) or next((_utc(h.created_at) for h in hist if h.new_state == "active"), None)
    end = _utc(mission.end_time) or next((_utc(h.created_at) for h in reversed(hist) if h.new_state in ("completed", "aborted")), None)
    sessions = db.execute(select(SimulationSession).where(SimulationSession.mission_id == mission.id)).scalars().all()
    for s in sessions:
        if s.started_at and (start is None or _utc(s.started_at) < start):
            start = _utc(s.started_at)
        if s.ended_at and (end is None or _utc(s.ended_at) > end):
            end = _utc(s.ended_at)
    det_times = [_utc(t) for t in db.execute(select(Detection.inferred_at).where(Detection.mission_id == mission.id)).scalars()]
    if start is None and det_times:
        start = min(det_times)
    if end is None:
        if mission.status == "active" and start is not None:
            end = datetime.now(timezone.utc)
        elif det_times:
            end = max(det_times)
    if start is None or end is None or end <= start:
        return None
    return start, end


def _t(at: datetime, t0: datetime) -> float:
    return round((_utc(at) - t0).total_seconds(), 3)


def _tracks(db: Session, drone_ids: list[uuid.UUID], start: datetime, end: datetime, t0: datetime, max_points: int) -> dict[str, list]:
    out: dict[str, list] = {str(d): [] for d in drone_ids}
    if not drone_ids:
        return out
    rows = db.execute(select(DroneTelemetry).where(DroneTelemetry.drone_id.in_(drone_ids), DroneTelemetry.timestamp >= start - PAD,
                                                   DroneTelemetry.timestamp <= end + PAD).order_by(DroneTelemetry.drone_id, DroneTelemetry.timestamp)
                      ).scalars()
    for r in rows:
        out[str(r.drone_id)].append([_t(r.timestamp, t0), r.lat, r.lon, round(float(r.alt), 2), round(float(r.speed), 2),
                                     round(float(r.heading), 1), round(float(r.soc), 1), r.link_type])
    for k, pts in out.items():
        if len(pts) > max_points:  # uniform decimation; keep the last sample
            step = len(pts) / max_points
            out[k] = [pts[int(i * step)] for i in range(max_points - 1)] + [pts[-1]]
    return out


def sim_clock(pairs: list[tuple[float, float]]):
    """sim_t → wall epoch, piecewise linear through (sim_t, wall) pairs from simulation
    events (handles speed changes and pauses); outside the range the end segment's
    slope (or 1.0) is extended."""
    pts: list[tuple[float, float]] = []
    for st, w in sorted(pairs):
        if pts and (st <= pts[-1][0] or w < pts[-1][1]):
            continue  # keep it monotonic
        pts.append((st, w))
    if not pts:
        return None

    def f(st: float) -> float:
        if len(pts) == 1:
            return pts[0][1] + (st - pts[0][0])
        if st <= pts[0][0]:
            (a, wa), (b, wb) = pts[0], pts[1]
        elif st >= pts[-1][0]:
            (a, wa), (b, wb) = pts[-2], pts[-1]
        else:
            i = next(k for k in range(1, len(pts)) if pts[k][0] >= st)
            (a, wa), (b, wb) = pts[i - 1], pts[i]
        slope = (wb - wa) / (b - a) if b > a else 1.0
        return wa + (st - a) * slope

    return f


def _sim_tracks(db: Session, mission: Mission, drone_ids: list[uuid.UUID], t0: datetime, max_points: int) -> dict[str, list]:
    """Recorded SITL tracks (simulation_drone_instances.track: [sim_t, lat, lon, alt, truth_lat, truth_lon]) for drones
    whose telemetry was not persisted, mapped onto the wall clock via the session's simulation events."""
    out: dict[str, list] = {}
    if not drone_ids:
        return out
    sessions = db.execute(select(SimulationSession).where(SimulationSession.mission_id == mission.id)).scalars().all()
    for sess in sessions:
        pairs = [(float(e.sim_time_s), _utc(e.created_at).timestamp()) for e in db.execute(
            select(SimulationEvent).where(SimulationEvent.session_id == sess.id, SimulationEvent.sim_time_s.is_not(None))).scalars()]
        clock = sim_clock(pairs)
        if clock is None:
            continue
        for inst in db.execute(select(SimulationDroneInstance).where(SimulationDroneInstance.session_id == sess.id,
                                                                    SimulationDroneInstance.drone_id.in_(drone_ids))).scalars():
            pts = []
            for p in inst.track or []:
                try:
                    wall = clock(float(p[0]))
                    pts.append([round(wall - t0.timestamp(), 3), float(p[1]), float(p[2]), round(float(p[3]), 2), None, None, None, "sitl"])
                except (TypeError, ValueError, IndexError):
                    continue
            if pts:
                pts.sort(key=lambda r: r[0])
                if len(pts) > max_points:
                    step = len(pts) / max_points
                    pts = [pts[int(i * step)] for i in range(max_points - 1)] + [pts[-1]]
                out.setdefault(str(inst.drone_id), []).extend(pts)
    return out


def _derived_events(drone_id: str, pts: list) -> list[dict]:
    ev: list[dict] = []
    airborne = None
    fired: set[float] = set()
    for p in pts:
        t, alt, soc = p[0], p[3], p[6]
        now_air = alt >= TAKEOFF_ALT_M
        if airborne is not None and now_air != airborne:
            ev.append({"t": t, "kind": "takeoff" if now_air else "landing", "category": "flight", "severity": "info", "drone_id": drone_id,
                       "message": "Take-off (altitude above 2 m)" if now_air else "Landing (altitude below 2 m)", "derived": True})
        airborne = now_air
        for th in BATTERY_THRESHOLDS:
            if soc is not None and soc <= th and th not in fired:
                fired.add(th)
                ev.append({"t": t, "kind": "battery_low", "category": "battery", "severity": "critical" if th <= 20 else "warning",
                           "drone_id": drone_id, "message": f"Battery at or below {th:.0f}% ({soc:.0f}%)", "derived": True,
                           "details": {"threshold_pct": th, "soc": soc}})
    for a, b in gaps([p[0] for p in pts], GAP_S):
        ev.append({"t": a, "kind": "telemetry_gap", "category": "link", "severity": "warning", "drone_id": drone_id,
                   "message": f"No telemetry for {b - a:.1f} s", "derived": True, "details": {"until_t": b, "gap_s": round(b - a, 1)}})
    return ev


def _video(db: Session, org_id: uuid.UUID, drone_ids: set[uuid.UUID], start: datetime, end: datetime, t0: datetime,
           list_segments) -> list[dict]:
    feeds = db.execute(select(VideoSource).where(VideoSource.organization_id == org_id, VideoSource.drone_id.in_(drone_ids))).scalars().all() \
        if drone_ids else []
    out = []
    for v in feeds:
        try:
            raw = list_segments(v)
            error = None
        except Exception as exc:  # relay down: replay still works without video
            raw, error = [], f"{type(exc).__name__}: {exc}"[:200]
        segs = []
        for s in raw:
            try:
                s_start = datetime.fromisoformat(str(s["start"]).replace("Z", "+00:00"))
                dur = float(s["duration"])
            except (KeyError, ValueError, TypeError):
                continue
            if s_start + timedelta(seconds=dur) < start or s_start > end:
                continue
            segs.append({"start": s_start.isoformat(), "start_t": _t(s_start, t0), "duration_s": round(dur, 3)})
        if not segs and error is None:
            continue  # feeds that recorded nothing during this mission are not listed
        out.append({"feed_id": str(v.id), "drone_id": str(v.drone_id), "label": v.label, "kind": v.kind,
                    "segments": sorted(segs, key=lambda s: s["start_t"]), "error": error})
    if out and all(f["error"] for f in out):  # relay unreachable: one entry is enough to say so
        out = out[:1]
    return out


def _relay_segments(v: VideoSource) -> list[dict]:
    from app.services.mission_control import video as videosvc

    return videosvc.recordings_for_path(v.path)


def build(db: Session, org_id: uuid.UUID, mission_id: uuid.UUID, max_points: int = 20000, include_video: bool = True,
          list_segments=None) -> dict[str, Any]:
    mission = get_mission(db, org_id, mission_id)
    drone_ids = mission_drone_ids(db, mission)
    window = mission_window(db, mission, drone_ids)
    if window is None:
        raise ReplayError("NO_RECORDED_DATA", "This mission has no recorded time window (it never became active)", 409)
    start, end = window
    t0 = start
    drones = db.execute(select(Drone).where(Drone.id.in_(drone_ids), Drone.organization_id == org_id)).scalars().all() if drone_ids else []
    drone_ids = {d.id for d in drones}  # never leak another organization's drone
    tracks = _tracks(db, sorted(drone_ids), start, end, t0, max_points)
    track_source = {k: "telemetry" if v else "none" for k, v in tracks.items()}
    missing = [d for d in sorted(drone_ids) if not tracks.get(str(d))]
    for k, pts in _sim_tracks(db, mission, missing, t0, max_points).items():
        tracks[k], track_source[k] = pts, "sitl_track"

    events: list[dict] = []
    for h in db.execute(select(MissionStateHistory).where(MissionStateHistory.mission_id == mission.id)
                        .order_by(MissionStateHistory.created_at)).scalars():
        events.append({"t": _t(h.created_at, t0), "kind": "mission_state", "category": "mission", "severity": "info", "drone_id": None,
                       "message": f"Mission {h.previous_state} → {h.new_state}" + (f": {h.reason}" if h.reason else ""),
                       "details": {"from": h.previous_state, "to": h.new_state}})
    if drone_ids:
        for c in db.execute(select(DroneCommand).where(DroneCommand.drone_id.in_(drone_ids), DroneCommand.requested_at >= start - PAD,
                                                       DroneCommand.requested_at <= end + PAD).order_by(DroneCommand.requested_at)).scalars():
            sev = "warning" if c.state in ("rejected", "failed", "timed_out") else "info"
            events.append({"t": _t(c.requested_at, t0), "kind": "command", "category": "command", "severity": sev, "drone_id": str(c.drone_id),
                           "message": f"{c.command} {c.state}" + (f" — {c.failure_reason}" if c.failure_reason else ""),
                           "details": {"command": c.command, "state": c.state, "by_role": c.user_role, "mode": c.mode}})
    fe_q = select(FlightEvent).where(FlightEvent.organization_id == org_id, FlightEvent.occurred_at >= start - PAD, FlightEvent.occurred_at <= end + PAD)
    fe_q = fe_q.where(or_(FlightEvent.mission_id == mission.id, FlightEvent.drone_id.in_(drone_ids))) if drone_ids else \
        fe_q.where(FlightEvent.mission_id == mission.id)
    for e in db.execute(fe_q.order_by(FlightEvent.occurred_at)).scalars():
        v = event_view(e)
        events.append({"t": _t(e.occurred_at, t0), "kind": e.kind, "category": e.kind.split("_")[0], "severity": e.severity,
                       "drone_id": v["drone_id"], "message": e.message, "source": e.source,
                       "details": {**v["details"], "geofence_id": v["geofence_id"], "response_status": e.response_status,
                                   "lat": e.latitude, "lon": e.longitude}})
    for se in db.execute(select(SimulationEvent).join(SimulationSession).where(SimulationSession.mission_id == mission.id)
                         .order_by(SimulationEvent.created_at)).scalars():
        events.append({"t": _t(se.created_at, t0), "kind": f"sim_{se.event_type}", "category": "simulation",
                       "severity": "warning" if "fail" in se.event_type or "lost" in se.event_type else "info",
                       "drone_id": str(se.drone_id) if se.drone_id else None, "source": "simulation",
                       "message": se.event_type.replace("_", " ") + (f" → {se.new_state}" if se.new_state else "") + (f" ({se.response})" if se.response else ""),
                       "details": se.details or {}})
    for did, pts in tracks.items():
        events.extend(_derived_events(did, pts))
    events.sort(key=lambda e: e["t"])

    detections = []
    for d in db.execute(select(Detection).where(Detection.mission_id == mission.id, Detection.organization_id == org_id)
                        .order_by(Detection.inferred_at)).scalars():
        detections.append({"id": str(d.id), "t": _t(d.inferred_at, t0), "at": _utc(d.inferred_at).isoformat(), "label": d.label,
                           "confidence": round(d.confidence, 4), "drone_id": str(d.drone_id) if d.drone_id else None, "provider": d.provider,
                           "latitude": d.latitude, "longitude": d.longitude, "location_error": d.location_error, "bbox": d.bbox or {},
                           "review_status": d.review_status, "has_thumbnail": d.thumbnail is not None,
                           "model": (d.details or {}).get("model")})

    sources = {drone_source(d) for d in drones}
    data_source = "none" if not sources else (sources.pop() if len(sources) == 1 else "mixed")
    geofences = [{"id": str(g.id), "name": g.name, "type": g.type, "altitude_max": g.altitude_max, "altitude_min": g.altitude_min,
                  "geometry": mapping(to_shape(g.geometry))}
                 for g in db.execute(select(Geofence).where(Geofence.organization_id == org_id, Geofence.active.is_(True))).scalars()]
    video = _video(db, org_id, drone_ids, start, end, t0, list_segments or _relay_segments) if include_video else []
    return {
        "mission": {"id": str(mission.id), "name": mission.name, "status": mission.status, "type": mission.mission_type,
                    "execution_mode": mission.execution_mode, "data_source": data_source,
                    "aoi": mapping(to_shape(mission.aoi_geometry)) if mission.aoi_geometry is not None else None},
        "time": {"t0": t0.isoformat(), "start": start.isoformat(), "end": end.isoformat(), "duration_s": round((end - start).total_seconds(), 3),
                 "reference": "backend UTC; all t values are seconds since t0", "gap_s": GAP_S, "video_clock_offset_s": 0.0},
        "drones": [{"id": str(d.id), "name": d.name, "uin": d.uin, "source": drone_source(d), "samples": len(tracks.get(str(d.id), [])),
                    "track_source": track_source.get(str(d.id), "none")}
                   for d in sorted(drones, key=lambda d: d.name)],
        "tracks": tracks,
        "track_fields": ["t", "lat", "lon", "alt", "speed", "heading", "soc", "link_type"],
        "events": events,
        "detections": detections,
        "geofences": geofences,
        "video": video,
    }
