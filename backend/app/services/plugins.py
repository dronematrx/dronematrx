"""Plugin registry (Sprint 9.2 D): the platform's real integrations in one place.

Each entry is an integration that exists in this codebase. Per organization the
registry stores an enable flag and *non-secret* settings (``plugin_configs``);
secrets (passwords, tokens, keys) stay in the server environment and are
reported only as "configured: yes/no", never returned.

Where switching a plugin off has an enforceable meaning it is enforced:
* ``px4_sim``          new simulation sessions are refused for the organization;
* ``hwbridge``         hardware-bridge start is refused;
* ``onnx_perception``  the perception worker skips the organization's drones;
* ``map_tiles``        the frontend falls back to "map unavailable".
Core infrastructure (database, bus, storage, video relay) cannot be switched off
from the UI; it can be configured through the environment and tested here.
"""
from __future__ import annotations

import re
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable
from urllib.parse import urlparse

import httpx
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.sprint9_10 import PluginConfig
from app.models.user import User
from app.repositories.audit_repository import AuditRepository

TILE_TEMPLATE_RE = re.compile(r"^https://[A-Za-z0-9.{}\-]+(:\d+)?/[^\s<>\"']*\{z\}[^\s<>\"']*\{x\}[^\s<>\"']*\{y\}[^\s<>\"']*$")
OSM_HOSTS = ("tile.openstreetmap.org",)


@dataclass
class Plugin:
    key: str
    name: str
    description: str
    version: Callable[[], str]
    toggleable: bool
    config_fields: dict[str, dict] = field(default_factory=dict)  # name -> {type, default, ...}
    secrets: tuple[str, ...] = ()
    test: Callable[[dict], tuple[bool, str]] = lambda cfg: (True, "")  # noqa: E731


def _v(mod: str, attr: str = "__version__") -> Callable[[], str]:
    def get() -> str:
        try:
            m = __import__(mod, fromlist=[attr])
            return str(getattr(m, attr))
        except Exception:  # noqa: BLE001
            return "not installed"
    return get


def _http_ok(url: str, auth=None, headers=None) -> tuple[bool, str]:
    try:
        t0 = time.perf_counter()
        r = httpx.get(url, timeout=4.0, auth=auth, headers=headers)
        ms = (time.perf_counter() - t0) * 1000
    except httpx.HTTPError as exc:
        return False, f"unreachable ({type(exc).__name__})"
    if r.status_code >= 400:
        return False, f"HTTP {r.status_code}"
    return True, f"HTTP {r.status_code} in {ms:.0f} ms"


def _test_sim(cfg: dict) -> tuple[bool, str]:
    return _http_ok(get_settings().SIMHOST_URL.rstrip("/") + "/health")


def _test_mediamtx(cfg: dict) -> tuple[bool, str]:
    s = get_settings()
    return _http_ok(s.MEDIAMTX_API_URL.rstrip("/") + "/v3/paths/list", auth=(s.MEDIAMTX_USER, s.MEDIAMTX_PASS))


def _test_storage(cfg: dict) -> tuple[bool, str]:
    from app.services.system_health import check_storage
    r = check_storage()
    return r["status"] == "ok", r["message"]


def _test_nats(cfg: dict) -> tuple[bool, str]:
    import socket
    u = urlparse(get_settings().NATS_URL)
    try:
        socket.create_connection((u.hostname or "localhost", u.port or 4222), 3).close()
        return True, "server reachable"
    except OSError as exc:
        return False, f"unreachable ({exc.__class__.__name__})"


def _test_hwbridge(cfg: dict) -> tuple[bool, str]:
    ok, msg = _http_ok(get_settings().HWBRIDGE_URL.rstrip("/") + "/health")
    return ok, msg if ok else f"{msg} — the bridge runs on the operator's PC and is started from Drone Setup"


def _test_onnx(cfg: dict) -> tuple[bool, str]:
    try:
        import onnxruntime as ort
    except ImportError:
        return False, "onnxruntime not installed"
    from pathlib import Path
    bundled = Path(__file__).resolve().parents[2] / "model_store" / "bundled" / "yolov8n.onnx"
    provs = ort.get_available_providers()
    return True, f"providers: {', '.join(provs)}; bundled YOLOv8n {'present' if bundled.exists() else 'not downloaded'}"


def _test_tiles(cfg: dict) -> tuple[bool, str]:
    url = (cfg.get("tile_url") or DEFAULT_TILE_URL).replace("{s}", "a").replace("{z}", "0").replace("{x}", "0").replace("{y}", "0")
    return _http_ok(url, headers={"User-Agent": "DroneMatrX-healthcheck/1.0"})


DEFAULT_TILE_URL = "https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"

REGISTRY: dict[str, Plugin] = {p.key: p for p in [
    Plugin("px4_sim", "PX4 SITL simulation host", "Gazebo / SIH flight simulation of PX4 vehicles (simhost container).",
           lambda: "PX4 v1.15.4", True, test=_test_sim),
    Plugin("mediamtx", "MediaMTX video relay", "WebRTC/RTSP relay, DVR recording and playback for drone cameras.",
           lambda: "1.9.3", False, secrets=("MEDIAMTX_PASS",), test=_test_mediamtx),
    Plugin("object_storage", "Object storage (MinIO / S3)", "Reports, exports and models; signed download links.",
           _v("minio"), False, secrets=("MINIO_SECRET_KEY",), test=_test_storage),
    Plugin("nats", "NATS JetStream", "Telemetry and command bus between drones, simulator and backend.",
           _v("nats"), False, test=_test_nats),
    Plugin("hwbridge", "Hardware bridge", "Local USB/serial bridge to real flight controllers and SiK radios.",
           lambda: "1.0", True, secrets=("HWBRIDGE_TOKEN",), test=_test_hwbridge),
    Plugin("onnx_perception", "ONNX perception runtime", "Object detection on simulated drones' camera feeds (Sprint 8).",
           _v("onnxruntime"), True,
           config_fields={"max_fps": {"type": "number", "min": 0.5, "max": 10, "default": 2.0}},
           test=_test_onnx),
    Plugin("map_tiles", "Map tiles", "Base-map tile source for every map. Viewed tiles are cached for offline use.",
           lambda: "XYZ", True,
           config_fields={"tile_url": {"type": "tile_url", "default": DEFAULT_TILE_URL},
                          "attribution": {"type": "string", "max": 200, "default": "© OpenStreetMap contributors"},
                          "offline_prefetch": {"type": "bool", "default": False},
                          "max_cached_tiles": {"type": "number", "min": 100, "max": 20000, "default": 3000}},
           test=_test_tiles),
]}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _row(db: Session, org_id: uuid.UUID, key: str, create: bool = False) -> PluginConfig | None:
    row = db.execute(select(PluginConfig).where(PluginConfig.organization_id == org_id, PluginConfig.plugin_key == key)).scalar_one_or_none()
    if row is None and create:
        row = PluginConfig(organization_id=org_id, plugin_key=key, enabled=True, config={})
        db.add(row)
        db.flush()
    return row


def _defaults(p: Plugin) -> dict:
    return {k: f.get("default") for k, f in p.config_fields.items()}


def effective_config(db: Session, org_id: uuid.UUID, key: str) -> dict:
    p = REGISTRY[key]
    row = _row(db, org_id, key)
    return {**_defaults(p), **((row.config if row else None) or {})}


def is_enabled(db: Session, org_id: uuid.UUID, key: str) -> bool:
    row = _row(db, org_id, key)
    return True if row is None else bool(row.enabled)


def require_enabled(db: Session, org_id: uuid.UUID, key: str) -> None:
    if not is_enabled(db, org_id, key):
        raise HTTPException(409, f"The '{REGISTRY[key].name}' plugin is disabled for this organization (Settings › Plugins)")


def validate_config(p: Plugin, cfg: dict) -> dict:
    out: dict[str, Any] = {}
    for k, v in cfg.items():
        spec = p.config_fields.get(k)
        if spec is None:
            raise HTTPException(422, f"'{k}' is not a setting of {p.name}")
        t = spec["type"]
        if t == "number":
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not (spec["min"] <= v <= spec["max"]):
                raise HTTPException(422, f"'{k}' must be a number between {spec['min']} and {spec['max']}")
        elif t == "bool":
            if not isinstance(v, bool):
                raise HTTPException(422, f"'{k}' must be true or false")
        elif t == "string":
            if not isinstance(v, str) or len(v) > spec.get("max", 200) or "<" in v:
                raise HTTPException(422, f"'{k}' must be plain text of at most {spec.get('max', 200)} characters")
        elif t == "tile_url":
            if not isinstance(v, str) or not TILE_TEMPLATE_RE.match(v.replace("{s}", "a")):
                raise HTTPException(422, "Tile URL must be an https XYZ template containing {z}, {x} and {y}")
        out[k] = v
    if p.key == "map_tiles":
        merged = {**_defaults(p), **cfg}
        host = urlparse(str(merged.get("tile_url", "")).replace("{s}", "a")).hostname or ""
        if merged.get("offline_prefetch") and any(host.endswith(h) for h in OSM_HOSTS):
            raise HTTPException(422, "Area prefetch is not allowed for openstreetmap.org tiles (OSM tile usage policy). "
                                     "Configure a tile server you operate or license to enable it.")
    return out


def view(db: Session, org_id: uuid.UUID, p: Plugin) -> dict:
    row = _row(db, org_id, p.key)
    s = get_settings()
    return {
        "key": p.key, "name": p.name, "description": p.description, "version": p.version(), "toggleable": p.toggleable,
        "enabled": True if row is None else row.enabled,
        "config": {**_defaults(p), **((row.config if row else None) or {})},
        "config_fields": p.config_fields,
        # names only, and whether a value is present: never the value
        "secrets": [{"name": n, "configured": bool(getattr(s, n, ""))} for n in p.secrets],
        "status": (row.last_status if row else None) or "unknown",
        "last_checked_at": row.last_checked_at.isoformat() if row and row.last_checked_at else None,
        "last_success_at": row.last_success_at.isoformat() if row and row.last_success_at else None,
        "last_error": row.last_error if row else None,
    }


def get_plugin(key: str) -> Plugin:
    p = REGISTRY.get(key)
    if p is None:
        raise HTTPException(404, "Unknown plugin")
    return p


def update(db: Session, user: User, key: str, enabled: bool | None, config: dict | None, confirm: bool, ip: str | None) -> dict:
    p = get_plugin(key)
    row = _row(db, user.organization_id, key, create=True)
    before = {"enabled": row.enabled, "config": dict(row.config or {})}
    if enabled is not None and enabled != row.enabled:
        if not p.toggleable:
            raise HTTPException(409, f"{p.name} is core infrastructure and cannot be switched off here")
        if not enabled and not confirm:
            raise HTTPException(428, "Disabling a plugin needs confirm=true")
        row.enabled = enabled
        # "disabled" describes the switch, not a probe result; once re-enabled the state is
        # unknown until the next test (never show a stale "disabled" on an enabled plugin)
        row.last_status = "disabled" if not enabled else "unknown"
    if config is not None:
        row.config = {**(row.config or {}), **validate_config(p, config)}
    row.updated_by = user.id
    after = {"enabled": row.enabled, "config": dict(row.config or {})}
    if before != after:
        action = "plugin_disabled" if before["enabled"] and not after["enabled"] else \
            "plugin_enabled" if not before["enabled"] and after["enabled"] else "plugin_configured"
        AuditRepository(db).record(user.id, action, "plugin", key, ip, {"before": before, "after": after})
    else:
        db.commit()
    return view(db, user.organization_id, p)


def run_test(db: Session, user: User, key: str, ip: str | None) -> dict:
    from app.services import notifications
    p = get_plugin(key)
    row = _row(db, user.organization_id, key, create=True)
    cfg = effective_config(db, user.organization_id, key)
    try:
        ok, msg = p.test(cfg)
    except Exception as exc:  # noqa: BLE001
        ok, msg = False, f"test crashed: {type(exc).__name__}"
    now = _now()
    row.last_checked_at = now
    if ok:
        row.last_success_at, row.last_status, row.last_error = now, "ok", None
    else:
        row.last_status, row.last_error = "down", msg[:500]
        notifications.notify(db, user.organization_id, "plugin", "error", f"Plugin check failed: {p.name}", msg,
                             dedupe_key=f"plugin:{key}:fail:{now.isoformat()}", min_role="OPERATOR",
                             details={"plugin": key})
    AuditRepository(db).record(user.id, "plugin_tested", "plugin", key, ip, {"ok": ok, "message": msg[:300]},
                               outcome="success" if ok else "failure")
    return {"ok": ok, "message": msg, **view(db, user.organization_id, p)}
