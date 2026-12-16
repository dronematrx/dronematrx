"""System health (Sprint 9.2 E). Every component is *probed*; nothing is shown
healthy because its configuration exists.

Status vocabulary: ok | degraded | down | disabled (switched off by
configuration) | not_used (not part of this deployment, e.g. Redis).

A background monitor re-checks every HEALTH_INTERVAL_S and raises a
``system`` notification (operators and admins) when a component changes from
ok to degraded/down, and again when it recovers.
"""
from __future__ import annotations

import asyncio
import logging
import socket
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Any, Callable
from urllib.parse import urlparse

import httpx
from sqlalchemy import func, select, text

from app.core.config import get_settings

logger = logging.getLogger("dronematrx.health")

HEALTH_INTERVAL_S = 30.0
PROBE_TIMEOUT_S = 3.0
STARTED_AT = time.time()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _result(name: str, label: str, status: str, message: str, latency_ms: float | None = None, **details: Any) -> dict:
    return {"name": name, "label": label, "status": status, "message": message,
            "latency_ms": None if latency_ms is None else round(latency_ms, 1), "details": details, "checked_at": _now().isoformat()}


def _timed(fn: Callable[[], Any]) -> tuple[Any, float]:
    t0 = time.perf_counter()
    out = fn()
    return out, (time.perf_counter() - t0) * 1000


# ------------------------------------------------------------------ individual probes

def check_api() -> dict:
    s = get_settings()
    return _result("api", "Backend API", "ok", f"serving; up {int(time.time() - STARTED_AT)} s", 0.0,
                   environment=s.ENVIRONMENT, version="0.5.0")


def check_database(session_factory) -> dict:
    try:
        def q():
            with session_factory() as db:
                db.execute(text("SELECT 1"))
                ext = dict(db.execute(text("SELECT extname, extversion FROM pg_extension WHERE extname IN ('postgis', 'timescaledb')")).all())
                return ext
        ext, ms = _timed(q)
    except Exception as exc:  # noqa: BLE001
        return _result("database", "PostgreSQL / PostGIS / TimescaleDB", "down", f"query failed: {type(exc).__name__}")
    missing = [e for e in ("postgis", "timescaledb") if e not in ext]
    status = "degraded" if missing else ("degraded" if ms > 500 else "ok")
    msg = f"missing extension(s): {', '.join(missing)}" if missing else f"SELECT 1 in {ms:.0f} ms"
    return _result("database", "PostgreSQL / PostGIS / TimescaleDB", status, msg, ms, extensions=ext)


def check_nats(runtime_getter) -> dict:
    s = get_settings()
    rt = runtime_getter() if runtime_getter else None
    if rt is not None:
        ok = bool(rt.bus.connected)
        return _result("nats", "NATS JetStream (telemetry bus)", "ok" if ok else "down",
                       "client connected" if ok else "client disconnected; telemetry pipeline stalled")
    u = urlparse(s.NATS_URL)
    try:
        _, ms = _timed(lambda: socket.create_connection((u.hostname or "localhost", u.port or 4222), PROBE_TIMEOUT_S).close())
        return _result("nats", "NATS JetStream (telemetry bus)", "disabled",
                       f"server reachable ({ms:.0f} ms) but the telemetry runtime is switched off in this process", ms)
    except OSError as exc:
        return _result("nats", "NATS JetStream (telemetry bus)", "down", f"unreachable: {exc.__class__.__name__}")


def check_redis() -> dict:
    return _result("redis", "Redis", "not_used", "not part of this deployment (state lives in PostgreSQL, NATS and process memory)")


def check_websocket(connections) -> dict:
    n = connections.active_count if connections is not None else 0
    dropped = getattr(connections, "dropped", 0)
    return _result("websocket", "WebSocket (real-time channel)", "ok", f"{n} client(s) connected; {dropped} dropped since start", 0.0,
                   clients=n, dropped=dropped)


def check_storage() -> dict:
    from app.services.storage import get_storage
    try:
        st = get_storage()
        key = f"_health/probe-{uuid.uuid4().hex}.txt"

        def roundtrip():
            st.put_bytes(key, b"ok", "text/plain")
            size = st.stat(key)
            st.delete(key)
            return size
        size, ms = _timed(roundtrip)
        ok = size == 2
        return _result("storage", f"Object storage ({st.name})", "ok" if ok else "degraded",
                       f"write/read/delete round trip in {ms:.0f} ms" if ok else "round trip returned wrong size", ms, backend=st.name)
    except Exception as exc:  # noqa: BLE001
        return _result("storage", "Object storage", "down", f"round trip failed: {type(exc).__name__}: {str(exc)[:160]}")


def _http(name: str, label: str, url: str, ok_msg: Callable[[httpx.Response], str], auth: tuple[str, str] | None = None) -> dict:
    try:
        r, ms = _timed(lambda: httpx.get(url, timeout=PROBE_TIMEOUT_S, auth=auth))
    except httpx.HTTPError as exc:
        return _result(name, label, "down", f"unreachable: {type(exc).__name__}")
    if r.status_code >= 400:
        return _result(name, label, "degraded", f"HTTP {r.status_code}", ms)
    return _result(name, label, "ok" if ms < 1500 else "degraded", ok_msg(r), ms)


def check_simulation() -> dict:
    s = get_settings()

    def msg(r: httpx.Response) -> str:
        try:
            j = r.json()
            cap = j.get("max_instances")
            return f"simhost up; capacity {cap} PX4 instance(s)" if cap is not None else "simhost up"
        except ValueError:
            return "simhost up"
    return _http("simulation", "Simulation host (PX4 SITL)", s.SIMHOST_URL.rstrip("/") + "/health", msg)


def check_video() -> dict:
    s = get_settings()
    return _http("video", "Video relay (MediaMTX)", s.MEDIAMTX_API_URL.rstrip("/") + "/v3/paths/list",
                 lambda r: f"{len(r.json().get('items', []))} active path(s)", auth=(s.MEDIAMTX_USER, s.MEDIAMTX_PASS))


def check_workers(safety_getter, perception_getter) -> dict:
    from app.services.jobs import runner
    p = runner.probe()
    parts, status = [], "ok"
    if not p["ok"]:
        status, parts = "down", [f"job pool did not run a no-op within 2 s ({p['active_jobs']} active)"]
    else:
        parts.append(f"job pool alive ({p['latency_ms']:.0f} ms, {p['active_jobs']}/{p['workers']} busy)")
    safety = safety_getter() if safety_getter else None
    if safety is None:
        parts.append("geofence monitor disabled")
    else:
        at = (safety.last_tick or {}).get("at")
        age = None if at is None else time.time() - at
        if age is None or age > 5:
            status = "down" if status == "down" else "degraded"
            parts.append("geofence monitor not ticking" if age is None else f"geofence monitor last tick {age:.0f} s ago")
        else:
            parts.append(f"geofence monitor ticking (last {age:.1f} s ago)")
    perception = perception_getter() if perception_getter else None
    if perception is not None:
        parts.append(f"perception threads: {len(getattr(perception, 'threads', {}))}")
    return _result("workers", "Background workers", status, "; ".join(parts), p["latency_ms"], job_pool=p)


def check_uav(session_factory) -> dict:
    from app.models.drone import Drone
    try:
        with session_factory() as db:
            cutoff = _now() - timedelta(seconds=10)
            rows = db.execute(select(Drone.simulated, Drone.hardware, func.count(),
                                     func.count().filter(Drone.last_telemetry_at >= cutoff))
                              .where(Drone.active.is_(True)).group_by(Drone.simulated, Drone.hardware)).all()
    except Exception as exc:  # noqa: BLE001
        return _result("uav", "UAV connectivity", "down", f"query failed: {type(exc).__name__}")
    hw_total = sum(r[2] for r in rows if r[1])
    hw_live = sum(r[3] for r in rows if r[1])
    sim_total = sum(r[2] for r in rows if r[0] and not r[1])
    sim_live = sum(r[3] for r in rows if r[0] and not r[1])
    msg = f"hardware: {hw_live}/{hw_total} reporting; simulated: {sim_live}/{sim_total} reporting (last 10 s)"
    # Nothing flying is not a fault; a registered hardware aircraft that stopped reporting is only
    # known to be a problem while it is expected to fly, so this stays informational.
    return _result("uav", "UAV connectivity", "ok", msg, None, hardware_live=hw_live, hardware_total=hw_total,
                   simulated_live=sim_live, simulated_total=sim_total)


# ------------------------------------------------------------------ aggregate + monitor

class HealthService:
    def __init__(self, session_factory, connections=None, runtime_getter=None, safety_getter=None, perception_getter=None):
        self.session_factory = session_factory
        self.connections = connections
        self.runtime_getter = runtime_getter
        self.safety_getter = safety_getter
        self.perception_getter = perception_getter
        self.last: dict | None = None
        self.last_success_at: dict[str, str] = {}
        self._pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="dmx-health")
        self._task: asyncio.Task | None = None
        self._prev: dict[str, str] = {}

    def run_checks(self) -> dict:
        probes = {
            "api": check_api,
            "database": lambda: check_database(self.session_factory),
            "nats": lambda: check_nats(self.runtime_getter),
            "redis": check_redis,
            "websocket": lambda: check_websocket(self.connections),
            "storage": check_storage,
            "simulation": check_simulation,
            "video": check_video,
            "workers": lambda: check_workers(self.safety_getter, self.perception_getter),
            "uav": lambda: check_uav(self.session_factory),
        }
        t0 = time.perf_counter()
        futures = {k: self._pool.submit(fn) for k, fn in probes.items()}
        results = []
        for k, f in futures.items():
            try:
                results.append(f.result(timeout=PROBE_TIMEOUT_S + 2))
            except Exception as exc:  # noqa: BLE001
                results.append(_result(k, k, "down", f"check failed: {type(exc).__name__}"))
        for r in results:
            if r["status"] == "ok":
                self.last_success_at[r["name"]] = r["checked_at"]
            r["last_success_at"] = self.last_success_at.get(r["name"])
        bad = [r for r in results if r["status"] in ("down", "degraded")]
        overall = "down" if any(r["status"] == "down" and r["name"] in ("database", "api") for r in results) else \
            "degraded" if bad else "ok"
        self.last = {"overall": overall, "checked_at": _now().isoformat(), "duration_ms": round((time.perf_counter() - t0) * 1000, 1),
                     "components": results}
        return self.last

    def _notify_transitions(self, snapshot: dict) -> None:
        from app.models.organization import Organization
        from app.services import notifications
        changes = []
        for r in snapshot["components"]:
            prev = self._prev.get(r["name"])
            cur = r["status"]
            self._prev[r["name"]] = cur
            if prev is None or prev == cur or cur in ("disabled", "not_used") or prev in ("disabled", "not_used"):
                continue
            if cur in ("down", "degraded") or (prev in ("down", "degraded") and cur == "ok"):
                changes.append(r)
        if not changes:
            return
        with self.session_factory() as db:
            orgs = db.execute(select(Organization.id)).scalars().all()
            for r in changes:
                sev = "success" if r["status"] == "ok" else "error" if r["status"] == "down" else "warning"
                title = f"{r['label']}: {'recovered' if r['status'] == 'ok' else r['status']}"
                for org in orgs:
                    notifications.notify(db, org, "system", sev, title, r["message"], min_role="OPERATOR",
                                         dedupe_key=f"health:{r['name']}:{r['status']}:{r['checked_at']}",
                                         details={"component": r["name"], "status": r["status"]})
            db.commit()

    async def start(self) -> None:
        self._task = asyncio.create_task(self._loop(), name="system-health")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        self._pool.shutdown(wait=False, cancel_futures=True)

    async def _loop(self) -> None:
        loop = asyncio.get_running_loop()
        while True:
            try:
                snap = await loop.run_in_executor(None, self.run_checks)
                await loop.run_in_executor(None, self._notify_transitions, snap)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                logger.exception("health check cycle failed")
            await asyncio.sleep(HEALTH_INTERVAL_S)
