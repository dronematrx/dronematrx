"""Runtime geofence enforcement + link-loss / low-battery recovery (1 Hz per drone).

The decision logic is a pure state machine (`SafetyMonitor.step`) fed with
snapshots and a clock, so timing rules are tested exactly:

* breach detected on the first tick that sees a violating, FRESH position
  (≤ 1 tick = 1 s at 1 Hz after the telemetry frame arrives);
* grace period (policy, default 5 s): returning inside clears the breach;
* after grace: automatic RTL — only if every condition holds:
    - telemetry fresh (age ≤ GEOFENCE_TELEMETRY_MAX_AGE_S),
    - the drone is airborne and not already returning / landing,
    - policy action is rtl, and auto-RTH is enabled for this source
      (simulation: GEOFENCE_AUTO_RTH_SIM; hardware: GEOFENCE_AUTO_RTH_HARDWARE,
      off by default → alert-only, the pilot must act);
  the command then goes through CommandService, which applies its own gates
  (pilot override, flight permission, freshness). A refusal is logged, never
  retried in a tight loop (at most 3 attempts, one per grace period);
* stale telemetry: the position is NOT evaluated as current; one
  "cannot verify" warning is raised, and no command is sent on old data;
* link loss (age > policy timeout while airborne): alert + the nearest
  feasible landing site is computed for the operator; the vehicle's own
  failsafe acts during the loss. On recovery the policy action is applied;
* low battery (≤ policy %): divert to the nearest feasible safe landing site
  (GOTO, then LAND on arrival), else RTL, else alert (vehicle failsafe).

Every decision becomes a flight_event (replay + reports) and a WebSocket alert.
"""
from __future__ import annotations

import asyncio
import logging
import secrets
import time
import uuid
from collections.abc import Callable
from datetime import timezone
from dataclasses import dataclass, field
from typing import Any

from geoalchemy2.shape import to_shape
from shapely.geometry import mapping
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.services.safety.zones import Site, ZoneSet, haversine_m, nearest_feasible, usable_range_m

logger = logging.getLogger("dronematrx.safety")
FLYING_ALT_M = 1.5
RETURNING_MODES = {"RTL", "SMART_RTL", "AUTO_RTL", "LAND", "AUTO.RTL", "AUTO.LAND"}
MAX_ATTEMPTS = 3
ARRIVAL_M = 8.0


@dataclass
class Snapshot:
    drone_id: str
    org_id: str
    name: str
    source: str  # simulation | hardware | demo
    lat: float | None
    lon: float | None
    alt: float | None
    battery: float | None
    armed: bool
    flight_mode: str | None
    age_s: float | None  # telemetry age at evaluation (None = never)
    max_speed: float | None = None
    endurance_min: float | None = None
    received_at: float | None = None  # monotonic receive time of the frame (latency measurement)

    @property
    def flying(self) -> bool:
        return bool(self.armed) and (self.alt or 0.0) > FLYING_ALT_M

    @property
    def returning(self) -> bool:
        return (self.flight_mode or "").upper() in RETURNING_MODES


@dataclass
class Policy:
    geofence_action: str = "rtl"
    geofence_grace_s: float = 5.0
    link_loss_timeout_s: float = 10.0
    link_loss_action: str = "safe_site"
    low_battery_pct: float = 30.0
    battery_reserve_pct: float = 15.0
    low_battery_action: str = "safe_site"


@dataclass
class Event:
    kind: str
    severity: str
    message: str
    snap: Snapshot
    response_status: str | None = None
    geofence_id: str | None = None
    details: dict = field(default_factory=dict)


@dataclass
class Command:
    snap: Snapshot
    command: str  # RTL | GOTO | LAND
    params: dict
    reason: str  # geofence | low_battery | link_restored | arrival


@dataclass
class DroneState:
    org: str = ""
    fence: str = "ok"  # ok | grace | responded
    breach_since: float | None = None
    breach_kinds: tuple = ()
    attempts: int = 0
    last_attempt: float | None = None
    stale_flagged: bool = False
    link_lost: bool = False
    battery_state: str = "ok"  # ok | diverting | landing | rtl | alerted
    divert_site: dict | None = None


@dataclass
class Settings:
    grace_default_s: float = 5.0
    max_age_s: float = 3.0
    auto_rth_sim: bool = True
    auto_rth_hardware: bool = False
    max_alt_m: float = 120.0


class SafetyMonitor:
    def __init__(self, settings: Settings):
        self.s = settings
        self.state: dict[str, DroneState] = {}

    # ------------------------------------------------------------ decisions

    def _auto_allowed(self, snap: Snapshot) -> tuple[bool, str]:
        if snap.source == "hardware" and not self.s.auto_rth_hardware:
            return False, "automatic RTH is disabled for real aircraft (GEOFENCE_AUTO_RTH_HARDWARE=false): the pilot must act"
        if snap.source != "hardware" and not self.s.auto_rth_sim:
            return False, "automatic RTH is disabled for simulation (GEOFENCE_AUTO_RTH_SIM=false)"
        return True, ""

    def step(self, now: float, snaps: list[Snapshot], zones: dict[str, ZoneSet], policies: dict[str, Policy],
             sites: dict[str, list[Site]]) -> tuple[list[Event], list[Command]]:
        events: list[Event] = []
        cmds: list[Command] = []
        seen = set()
        for snap in snaps:
            seen.add(snap.drone_id)
            st = self.state.setdefault(snap.drone_id, DroneState())
            st.org = snap.org_id
            pol = policies.get(snap.org_id, Policy(geofence_grace_s=self.s.grace_default_s))
            fresh = snap.age_s is not None and snap.age_s <= self.s.max_age_s and snap.lat is not None and snap.lon is not None

            # ---------------- link loss / stale telemetry
            if not fresh:
                lost = snap.age_s is None or snap.age_s > pol.link_loss_timeout_s
                if not st.stale_flagged and (st.fence != "ok" or st.battery_state != "ok" or snap.flying):
                    st.stale_flagged = True
                    events.append(Event("geofence_unverifiable", "warning", f"{snap.name}: telemetry {_age(snap)} old — position cannot be verified "
                                        "against geofences; no automatic action on stale data", snap, "monitoring_suspended",
                                        details={"age_s": snap.age_s}))
                if lost and not st.link_lost and (snap.flying or st.fence != "ok"):
                    st.link_lost = True
                    choice = self._site_for(snap, pol, sites, zones) if snap.lat is not None else None
                    events.append(Event("link_lost", "critical", f"{snap.name}: link lost for {_age(snap)} — the vehicle's own failsafe is in control"
                                        + (f"; nearest feasible landing site from last position: {choice.site.name}" if choice and choice.site else ""),
                                        snap, "vehicle_failsafe", details={"policy": pol.link_loss_action, "nearest_site": choice.to_dict() if choice else None}))
                continue
            if st.stale_flagged:
                st.stale_flagged = False
                events.append(Event("geofence_verified", "info", f"{snap.name}: fresh telemetry again; geofence monitoring resumed", snap, "monitoring"))
            if st.link_lost:
                st.link_lost = False
                events.append(Event("link_restored", "info", f"{snap.name}: link restored", snap, "link_restored"))
                if snap.flying and pol.link_loss_action == "safe_site" and not snap.returning and st.battery_state == "ok":
                    cmds += self._divert(now, snap, pol, sites, zones, st, events, "link_restored")

            # ---------------- geofence
            zs = zones.get(snap.org_id)
            violations = zs.evaluate(snap.lat, snap.lon, snap.alt) if zs is not None else []
            if not snap.flying:
                violations = []  # on the ground: nothing to enforce (pre-arm checks cover launch position)
            if violations:
                kinds = tuple(sorted(v.kind for v in violations))
                v0 = violations[0]
                det = {"violations": [v.to_dict() for v in violations]}
                if snap.received_at is not None:
                    det["detection_latency_s"] = round(now - snap.received_at, 3)
                if st.fence == "ok":
                    st.fence, st.breach_since, st.breach_kinds, st.attempts = "grace", now, kinds, 0
                    events.append(Event("geofence_breach", "critical", f"{snap.name}: {'; '.join(v.detail for v in violations)} — "
                                        f"{pol.geofence_grace_s:.0f} s to return before {('RTH' if pol.geofence_action == 'rtl' else 'escalation')}",
                                        snap, "grace_period", v0.zone_id, {**det, "grace_s": pol.geofence_grace_s}))
                elif st.fence == "grace" and now - st.breach_since >= pol.geofence_grace_s:
                    st.fence = "responded"
                    cmds += self._respond(now, snap, pol, st, events, v0, det)
                elif st.fence == "responded" and st.attempts and st.attempts < MAX_ATTEMPTS and not snap.returning \
                        and st.last_attempt is not None and now - st.last_attempt >= pol.geofence_grace_s and pol.geofence_action == "rtl":
                    ok, _ = self._auto_allowed(snap)
                    if ok:
                        st.attempts += 1
                        st.last_attempt = now
                        cmds.append(Command(snap, "RTL", {}, "geofence"))
                        events.append(Event("geofence_response", "critical", f"{snap.name}: still outside the geofence; RTH retry {st.attempts}/{MAX_ATTEMPTS}",
                                            snap, "rth_retry", v0.zone_id, det))
            elif st.fence != "ok":
                was = st.fence
                st.fence, st.breach_since, st.breach_kinds, st.attempts = "ok", None, (), 0
                events.append(Event("geofence_breach_cleared", "info", f"{snap.name}: back inside the geofence"
                                    + (" within the grace period" if was == "grace" else ""), snap, "cleared_in_grace" if was == "grace" else "resolved"))

            # ---------------- low battery
            if snap.flying and snap.battery is not None:
                if st.battery_state == "ok" and snap.battery <= pol.low_battery_pct and st.fence == "ok":
                    events.append(Event("battery_low", "warning", f"{snap.name}: battery {snap.battery:.0f}% ≤ {pol.low_battery_pct:.0f}% — "
                                        f"policy: {pol.low_battery_action}", snap, "low_battery", details={"battery": snap.battery}))
                    if pol.low_battery_action == "safe_site":
                        cmds += self._divert(now, snap, pol, sites, zones, st, events, "low_battery")
                    elif pol.low_battery_action == "rtl":
                        if self._auto_allowed(snap)[0] and not snap.returning:
                            st.battery_state = "rtl"
                            cmds.append(Command(snap, "RTL", {}, "low_battery"))
                        else:
                            st.battery_state = "alerted"
                    else:
                        st.battery_state = "alerted"
                        events.append(Event("battery_low", "critical", f"{snap.name}: low battery; vehicle failsafe expected to act", snap, "vehicle_failsafe"))
                elif st.battery_state == "diverting" and st.divert_site:
                    d = haversine_m(snap.lat, snap.lon, st.divert_site["latitude"], st.divert_site["longitude"])
                    if d <= ARRIVAL_M:
                        st.battery_state = "landing"
                        cmds.append(Command(snap, "LAND", {}, "arrival"))
                        events.append(Event("safe_site_arrival", "info", f"{snap.name}: arrived at {st.divert_site['name']} ({d:.0f} m); landing", snap, "landing",
                                            details={"site": st.divert_site}))
            elif not snap.flying and st.battery_state in ("landing", "diverting", "rtl"):
                if st.battery_state == "landing":
                    events.append(Event("safe_site_landed", "info", f"{snap.name}: landed at {st.divert_site['name'] if st.divert_site else 'site'}", snap, "landed"))
                st.battery_state, st.divert_site = "ok", None
        for gone in set(self.state) - seen:
            self.state.pop(gone, None)
        return events, cmds

    def _respond(self, now: float, snap: Snapshot, pol: Policy, st: DroneState, events: list[Event], v0, det) -> list[Command]:
        if pol.geofence_action != "rtl":
            events.append(Event("geofence_response", "critical", f"{snap.name}: grace expired; policy is alert-only — operator action required",
                                snap, "alert_only", v0.zone_id, det))
            return []
        ok, why = self._auto_allowed(snap)
        if not ok:
            events.append(Event("geofence_response", "critical", f"{snap.name}: grace expired; {why}", snap, "alert_only", v0.zone_id, det))
            return []
        if snap.returning:
            events.append(Event("geofence_response", "warning", f"{snap.name}: grace expired; already returning ({snap.flight_mode}) — no new command",
                                snap, "already_returning", v0.zone_id, det))
            return []
        st.attempts, st.last_attempt = 1, now
        events.append(Event("geofence_response", "critical", f"{snap.name}: grace expired — commanding RTH", snap, "rth_commanding", v0.zone_id, det))
        return [Command(snap, "RTL", {}, "geofence")]

    def _site_for(self, snap: Snapshot, pol: Policy, sites: dict[str, list[Site]], zones: dict[str, ZoneSet]):
        cruise = (snap.max_speed or 0) * 0.7 or None
        rng = usable_range_m(snap.battery, pol.battery_reserve_pct, snap.endurance_min, cruise)
        return nearest_feasible(snap.lat, snap.lon, sites.get(snap.org_id, []), zones.get(snap.org_id), rng, cruise)

    def _divert(self, now: float, snap: Snapshot, pol: Policy, sites, zones, st: DroneState, events: list[Event], reason: str) -> list[Command]:
        choice = self._site_for(snap, pol, sites, zones)
        ok, why = self._auto_allowed(snap)
        if choice.site is None:
            fallback = "RTL" if ok and not snap.returning else None
            st.battery_state = "rtl" if fallback else "alerted"
            events.append(Event("safe_site_unavailable", "critical", f"{snap.name}: {choice.reason}; "
                                + ("falling back to RTH" if fallback else f"no automatic action ({why or 'already returning'}) — vehicle failsafe / pilot"),
                                snap, "fallback_rtl" if fallback else "vehicle_failsafe", details={"choice": choice.to_dict(), "reason": reason}))
            return [Command(snap, "RTL", {}, reason)] if fallback else []
        site = choice.to_dict()["site"]
        if not ok:
            st.battery_state = "alerted"
            events.append(Event("safe_site_selected", "critical", f"{snap.name}: nearest feasible landing site {site['name']} "
                                f"({choice.distance_m:.0f} m) — {why}", snap, "alert_only", details={"choice": choice.to_dict(), "reason": reason}))
            return []
        st.battery_state, st.divert_site = "diverting", site
        events.append(Event("safe_site_selected", "warning", f"{snap.name}: diverting to {site['name']} ({choice.distance_m:.0f} m, {choice.reason})",
                            snap, "diverting", details={"choice": choice.to_dict(), "reason": reason}))
        alt = max(10.0, min(snap.alt or 30.0, 120.0))
        return [Command(snap, "GOTO", {"latitude": site["latitude"], "longitude": site["longitude"], "altitude_m": alt}, reason)]


def _age(s: Snapshot) -> str:
    return "unknown time" if s.age_s is None else f"{s.age_s:.0f} s"


# ====================================================================== runtime wiring


class SafetyService:
    """Owns the 1 Hz loop inside the app (app.state.safety)."""

    def __init__(self, session_factory: sessionmaker, connections: Any, runtime_getter: Callable[[], Any],
                 command_fn: Callable[[Command], dict] | None = None):
        s = get_settings()
        self.session_factory = session_factory
        self.connections = connections
        self.runtime_getter = runtime_getter
        self.monitor = SafetyMonitor(Settings(s.GEOFENCE_GRACE_S, s.GEOFENCE_TELEMETRY_MAX_AGE_S, s.GEOFENCE_AUTO_RTH_SIM,
                                              s.GEOFENCE_AUTO_RTH_HARDWARE, s.GEOFENCE_MAX_ALT_M))
        self.command_fn = command_fn
        self.period = 1.0 / max(0.2, s.GEOFENCE_CHECK_HZ)
        self._task: asyncio.Task | None = None
        self._cache: dict[str, tuple[float, Any]] = {}
        self.last_tick: dict = {}
        self.loop: asyncio.AbstractEventLoop | None = None

    async def start(self) -> None:
        self.loop = asyncio.get_running_loop()
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()

    async def _run(self) -> None:
        while True:
            t = time.monotonic()
            try:
                await asyncio.to_thread(self.tick)
            except Exception:  # never let the safety loop die
                logger.exception("safety tick failed")
            await asyncio.sleep(max(0.05, self.period - (time.monotonic() - t)))

    # ---------------------------------------------------------- inputs

    def _cached(self, key: str, ttl: float, fn):
        hit = self._cache.get(key)
        if hit and time.monotonic() - hit[0] < ttl:
            return hit[1]
        v = fn()
        self._cache[key] = (time.monotonic(), v)
        return v

    def invalidate(self) -> None:
        self._cache.clear()

    def load_context(self, db: Session, org_ids: set[str]) -> tuple[dict, dict, dict]:
        from app.models.geofence import Geofence
        from app.models.sprint7_8 import RecoveryPolicy, SafeLandingSite

        zones, policies, sites = {}, {}, {}
        for org in org_ids:
            def z(org=org):
                rows = db.execute(select(Geofence).where(Geofence.organization_id == uuid.UUID(org), Geofence.active.is_(True))).scalars().all()
                return ZoneSet.from_geojson([{"id": g.id, "name": g.name, "type": g.type, "geometry": mapping(to_shape(g.geometry)),
                                              "altitude_min": g.altitude_min, "altitude_max": g.altitude_max} for g in rows], self.monitor.s.max_alt_m)

            def p(org=org):
                r = db.get(RecoveryPolicy, uuid.UUID(org))
                return policy_from_row(r, self.monitor.s.grace_default_s)

            def si(org=org):
                return [Site(str(x.id), x.name, x.latitude, x.longitude, x.safety_class, x.availability, x.enabled)
                        for x in db.execute(select(SafeLandingSite).where(SafeLandingSite.organization_id == uuid.UUID(org))).scalars()]

            zones[org] = self._cached(f"z:{org}", 5, z)
            policies[org] = self._cached(f"p:{org}", 5, p)
            sites[org] = self._cached(f"s:{org}", 5, si)
        return zones, policies, sites

    def snapshots(self, db: Session) -> list[Snapshot]:
        from app.models.drone import Drone
        from app.services.flight_events import drone_source
        from app.services.mission_control import fleet as fleetsvc

        runtime = self.runtime_getter()
        live = fleetsvc.latest_telemetry(runtime)
        recv = fleetsvc.received_times(runtime)
        if not live:
            return []
        now_wall = fleetsvc.now_utc()
        mono = time.monotonic()
        ids = [uuid.UUID(k) for k in live]
        out = []
        for d in db.execute(select(Drone).where(Drone.id.in_(ids), Drone.active.is_(True))).scalars():
            t = live.get(str(d.id))
            last = fleetsvc.freshness_time(t, recv.get(str(d.id)))
            if last is not None and last.tzinfo is None:
                last = last.replace(tzinfo=timezone.utc)
            age = (now_wall - last).total_seconds() if last else None
            out.append(Snapshot(str(d.id), str(d.organization_id), d.name, drone_source(d), t.latitude, t.longitude, t.altitude, t.battery,
                                bool(t.armed), t.flight_mode, max(0.0, age) if age is not None else None, d.max_speed, d.endurance_minutes,
                                mono - age if age is not None else None))
        return out

    # ---------------------------------------------------------- tick

    def tick(self) -> dict:
        from app.services import flight_events

        t0 = time.perf_counter()
        with self.session_factory() as db:
            snaps = self.snapshots(db)
            zones, policies, sites = self.load_context(db, {s.org_id for s in snaps})
            events, cmds = self.monitor.step(time.monotonic(), snaps, zones, policies, sites)
            for e in events:
                self._record(db, e, flight_events)
            for c in cmds:
                self._command(db, c, flight_events)
        self.last_tick = {"drones": len(snaps), "events": len(events), "commands": len(cmds), "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2),
                          "at": time.time()}
        return self.last_tick

    def _record(self, db: Session, e: Event, flight_events) -> None:
        from app.models.drone import Drone

        drone = db.get(Drone, uuid.UUID(e.snap.drone_id))
        fe = flight_events.record(db, uuid.UUID(e.snap.org_id), e.kind, e.message, severity=e.severity, drone=drone, source=e.snap.source,
                                  geofence_id=uuid.UUID(e.geofence_id) if e.geofence_id else None, lat=e.snap.lat, lon=e.snap.lon, alt=e.snap.alt,
                                  response_status=e.response_status, details=e.details, mission_id=_mission_of(db, drone))
        self._broadcast({"type": "safety_alert", "data": flight_events.view(fe)}, e.snap.org_id)

    def _command(self, db: Session, c: Command, flight_events) -> None:
        from app.models.drone import Drone

        fn = self.command_fn or self._default_command
        try:
            res = fn(c)
            ok = res.get("state") in ("accepted", "dispatched", "completed")
            status = f"{c.command.lower()}_{res.get('state')}"
            msg = f"{c.snap.name}: {c.command} {res.get('state')}" + (f" — {res.get('failure_reason')}" if res.get("failure_reason") else "")
        except Exception as exc:  # CommandError (refused) or transport failure
            ok, status = False, f"{c.command.lower()}_refused"
            msg = f"{c.snap.name}: automatic {c.command} refused — {getattr(exc, 'message', str(exc))}"
            st = self.monitor.state.get(c.snap.drone_id)
            if st and c.reason in ("low_battery", "link_restored") and st.battery_state == "diverting":
                st.battery_state = "alerted"
        drone = db.get(Drone, uuid.UUID(c.snap.drone_id))
        fe = flight_events.record(db, uuid.UUID(c.snap.org_id), "safety_command", msg, severity="warning" if ok else "critical", drone=drone,
                                  source=c.snap.source, lat=c.snap.lat, lon=c.snap.lon, alt=c.snap.alt, response_status=status,
                                  details={"command": c.command, "params": c.params, "reason": c.reason}, mission_id=_mission_of(db, drone))
        self._broadcast({"type": "safety_alert", "data": flight_events.view(fe)}, c.snap.org_id)

    def _default_command(self, c: Command) -> dict:
        raise RuntimeError("no command executor configured")

    def _broadcast(self, payload: dict, org_id: str) -> None:
        if self.connections is None or self.loop is None:
            return
        self.loop.call_soon_threadsafe(lambda: asyncio.ensure_future(self.connections.broadcast_json(payload, organization_id=org_id)))


def _mission_of(db: Session, drone) -> uuid.UUID | None:
    if drone is None:
        return None
    from app.services.mission_control import fleet as fleetsvc

    m = fleetsvc.mission_assignments(db, drone.organization_id).get(str(drone.id))
    return uuid.UUID(m["mission_id"]) if m else None


def policy_from_row(r, grace_default: float = 5.0) -> Policy:
    if r is None:
        return Policy(geofence_grace_s=grace_default)
    return Policy(r.geofence_action, r.geofence_grace_s, r.link_loss_timeout_s, r.link_loss_action, r.low_battery_pct, r.battery_reserve_pct,
                  r.low_battery_action)


# ---------------------------------------------------------------------- system actor


def system_user(db: Session, org_id: uuid.UUID):
    """Per-organization service account used for automatic safety commands.
    active=False: it can never log in or hold a token; it only signs commands
    and audit entries so they are attributable to the safety monitor."""
    from app.core.security import hash_password
    from app.models.user import User

    email = f"safety-monitor+{org_id.hex[:12]}@system.dronematrx.invalid"
    u = db.execute(select(User).where(User.email == email)).scalars().first()
    if u is None:
        u = User(organization_id=org_id, email=email, password_hash=hash_password(secrets.token_urlsafe(32)),
                 full_name="Safety Monitor (system)", role="OPERATOR", active=False)
        db.add(u)
        db.commit()
        db.refresh(u)
    return u


def command_executor(session_factory: sessionmaker, commands_getter: Callable[[], Any]) -> Callable[[Command], dict]:
    """Route safety commands through CommandService (all of its gates apply)."""
    from app.services.mission_control import fc as fcsvc
    from app.services.mission_control import fleet as fleetsvc

    def run(c: Command) -> dict:
        svc = commands_getter()
        if svc is None:
            raise RuntimeError("command service unavailable")
        with session_factory() as db:
            org = uuid.UUID(c.snap.org_id)
            user = system_user(db, org)
            binding = fcsvc.active_binding(db, uuid.UUID(c.snap.drone_id))
            src = fleetsvc.telemetry_source(c.snap.drone_id, binding, fleetsvc.kinematic_drone_ids(svc.runtime_getter()))
            db.expunge(user)
        confirm = src if src in ("sitl", "hardware") else None
        return svc.execute(user, uuid.UUID(c.snap.drone_id), c.command, c.params, confirm, f"safety-{uuid.uuid4().hex}", time.perf_counter())

    return run
