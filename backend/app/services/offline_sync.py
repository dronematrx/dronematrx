"""Store-and-forward synchronisation of operations queued while offline (Sprint 10.4).

The client queues operations in IndexedDB with a random ``client_op_id`` and,
for edits, the server version it was based on (``base_updated_at``). On
reconnection it posts them here in order.

* **Idempotent**: the result of every op is stored under its client id; a
  replay (lost response, double tap, second tab) returns the stored result and
  changes nothing.
* **Authorised again**: the caller's *current* role and organization are
  checked for every op; being allowed when the op was queued is not enough.
* **No silent overwrite**: an edit based on an older server version than the
  current one is a *conflict* and is not applied; the response carries the
  server's version so the user can resolve it explicitly.
* **Timestamps**: the client's ``occurred_at`` is kept as event time (it is
  when the operator did it); ``received_at`` records when the server got it.
  Event times in the future (clock skew) are clamped to receipt time.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.permissions import has_permission
from app.models.drone import Drone
from app.models.mission import Mission
from app.models.mission_control import Detection
from app.models.sprint9_10 import OfflineSyncOp
from app.models.user import User
from app.repositories.audit_repository import AuditRepository

KINDS = ("mission_note", "mission_update", "detection_review")
EDITABLE_MISSION_FIELDS = {"name", "description"}
EDITABLE_STATES = {"draft", "planning"}
MAX_NOTE = 2000
MAX_AGE = timedelta(days=30)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_ts(v: Any) -> datetime | None:
    if not v:
        return None
    try:
        dt = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _same_version(server: datetime | None, base: datetime | None) -> bool:
    if server is None or base is None:
        return server is None and base is None
    s = server if server.tzinfo else server.replace(tzinfo=timezone.utc)
    return abs((s - base).total_seconds()) < 0.001


def _mission(db: Session, user: User, mid: Any) -> Mission | None:
    try:
        m = db.get(Mission, uuid.UUID(str(mid)))
    except ValueError:
        return None
    return m if m is not None and m.organization_id == user.organization_id else None


def _apply(db: Session, user: User, op: dict) -> tuple[str, dict]:
    kind = op.get("kind")
    p = op.get("payload") or {}
    if kind not in KINDS:
        return "rejected", {"error": f"unknown operation '{kind}'"}
    if not has_permission(user.role, "offline.sync"):
        return "rejected", {"error": f"role {user.role} may not apply offline changes"}
    occurred = _parse_ts(op.get("occurred_at")) or _now()
    if occurred > _now():
        occurred = _now()
    if _now() - occurred > MAX_AGE:
        return "rejected", {"error": "operation is older than 30 days"}

    if kind == "mission_note":
        m = _mission(db, user, p.get("mission_id"))
        text_ = str(p.get("text") or "").strip()
        if m is None:
            return "rejected", {"error": "mission not found"}
        if not text_ or len(text_) > MAX_NOTE:
            return "rejected", {"error": f"note must be 1-{MAX_NOTE} characters"}
        from app.services import flight_events
        drone = None
        if p.get("drone_id"):
            try:
                drone = db.get(Drone, uuid.UUID(str(p["drone_id"])))
            except ValueError:
                drone = None
            if drone is not None and drone.organization_id != user.organization_id:
                drone = None
        e = flight_events.record(db, user.organization_id, "operator_note", text_, severity="info", drone=drone, source="operator",
                                 mission_id=m.id, occurred_at=occurred, commit=False,
                                 details={"author": user.email, "offline": True, "client_op_id": op.get("client_op_id")})
        return "applied", {"flight_event_id": str(e.id), "occurred_at": occurred.isoformat()}

    if kind == "mission_update":
        m = _mission(db, user, p.get("mission_id"))
        if m is None:
            return "rejected", {"error": "mission not found"}
        changes = {k: v for k, v in (p.get("changes") or {}).items() if k in EDITABLE_MISSION_FIELDS}
        if not changes:
            return "rejected", {"error": f"only {', '.join(sorted(EDITABLE_MISSION_FIELDS))} can be edited offline"}
        server = {"updated_at": m.updated_at.replace(tzinfo=timezone.utc).isoformat() if m.updated_at else None, "name": m.name,
                  "description": (m.config or {}).get("description"), "status": m.status}
        if m.status not in EDITABLE_STATES:
            return "conflict", {"reason": f"mission is now '{m.status}' and can no longer be edited", "server": server}
        if not _same_version(m.updated_at, _parse_ts(p.get("base_updated_at"))):
            return "conflict", {"reason": "the mission changed on the server after you went offline", "server": server}
        if "name" in changes:
            name = str(changes["name"]).strip()
            if not name or len(name) > 255:
                return "rejected", {"error": "name must be 1-255 characters"}
            m.name = name
        if "description" in changes:
            m.config = {**(m.config or {}), "description": str(changes["description"])[:MAX_NOTE]}
        db.add(m)
        db.flush()
        db.refresh(m)
        return "applied", {"mission_id": str(m.id), "updated_at": m.updated_at.replace(tzinfo=timezone.utc).isoformat() if m.updated_at else None}

    # detection_review
    try:
        d = db.get(Detection, uuid.UUID(str(p.get("detection_id"))))
    except ValueError:
        d = None
    if d is None or d.organization_id != user.organization_id:
        return "rejected", {"error": "detection not found"}
    decision = p.get("decision")
    if decision not in ("accepted", "rejected"):
        return "rejected", {"error": "decision must be accepted or rejected"}
    if d.review_status != "pending":
        if d.review_status == decision:
            return "applied", {"detection_id": str(d.id), "review_status": d.review_status, "note": "already in this state"}
        return "conflict", {"reason": f"already {d.review_status} on the server", "server": {"review_status": d.review_status,
                                                                                              "reviewed_at": d.reviewed_at.isoformat() if d.reviewed_at else None}}
    d.review_status = decision
    d.reviewed_by = user.id
    d.reviewed_at = occurred
    if decision == "rejected":
        d.reject_reason = str(p.get("reason") or "")[:500] or None
    db.add(d)
    return "applied", {"detection_id": str(d.id), "review_status": decision}


def sync(db: Session, user: User, ops: list[dict], ip: str | None) -> list[dict]:
    results = []
    for op in ops:
        cid = str(op.get("client_op_id") or "")
        if not (8 <= len(cid) <= 80):
            results.append({"client_op_id": cid, "status": "rejected", "result": {"error": "client_op_id must be 8-80 characters"}})
            continue
        prior = db.get(OfflineSyncOp, cid)
        if prior is not None:
            if prior.organization_id != user.organization_id:
                results.append({"client_op_id": cid, "status": "rejected", "result": {"error": "operation id already used"}})
            else:
                results.append({"client_op_id": cid, "status": prior.status, "result": prior.result, "replayed": True})
            continue
        try:
            with db.begin_nested():
                status, result = _apply(db, user, op)
                if status != "applied":
                    raise _NotApplied(status, result)
                db.add(OfflineSyncOp(client_op_id=cid, organization_id=user.organization_id, user_id=user.id, kind=str(op.get("kind"))[:40],
                                     status=status, result=result, client_created_at=_parse_ts(op.get("occurred_at"))))
        except _NotApplied as na:
            status, result = na.status, na.result
            try:
                with db.begin_nested():
                    db.add(OfflineSyncOp(client_op_id=cid, organization_id=user.organization_id, user_id=user.id, kind=str(op.get("kind"))[:40],
                                         status=status, result=result, client_created_at=_parse_ts(op.get("occurred_at"))))
            except IntegrityError:
                pass
        except IntegrityError:  # the same op raced in from another tab: report the stored outcome
            prior = db.get(OfflineSyncOp, cid)
            status, result = (prior.status, prior.result) if prior else ("rejected", {"error": "concurrent duplicate"})
        results.append({"client_op_id": cid, "status": status, "result": result})
    counts = {s: sum(1 for r in results if r["status"] == s) for s in ("applied", "conflict", "rejected")}
    AuditRepository(db).record(user.id, "offline_sync", "offline_sync", None, ip, {"ops": len(ops), **counts,
                               "replayed": sum(1 for r in results if r.get("replayed"))})
    return results


class _NotApplied(Exception):
    def __init__(self, status: str, result: dict):
        super().__init__(status)
        self.status, self.result = status, result


def snapshot(db: Session, user: User, limit: int = 200) -> dict:
    """What a client keeps for offline use: missions (no admin data), with versions."""
    rows = db.execute(select(Mission).where(Mission.organization_id == user.organization_id).order_by(Mission.updated_at.desc()).limit(limit)).scalars().all()
    return {"generated_at": _now().isoformat(), "missions": [{
        "id": str(m.id), "name": m.name, "status": m.status, "mission_type": m.mission_type, "execution_mode": m.execution_mode,
        "description": (m.config or {}).get("description"), "template": m.template,
        "updated_at": m.updated_at.replace(tzinfo=timezone.utc).isoformat() if m.updated_at else None,
        "start_time": m.start_time.isoformat() if m.start_time else None, "end_time": m.end_time.isoformat() if m.end_time else None,
    } for m in rows]}
