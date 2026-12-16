"""Persistent notifications with real-time delivery (Sprint 9.4).

Order of operations (so nothing is lost on a reconnect):
1. ``notify()`` inserts the row in the caller's transaction. A unique
   ``(organization_id, dedupe_key)`` makes producers idempotent: the same
   event raised twice yields one notification.
2. Only after that transaction **commits** is the notification pushed over the
   existing ``/ws/telemetry`` socket (``{"type": "notification"}``), scoped by
   organization, addressee and minimum role. A rolled-back event never toasts.
3. Clients that were offline or reconnecting fetch ``GET /notifications?after=``.

Producers: flight events (geofence, battery, link, RTL), mission state changes,
system-health transitions, plugin checks and security events.
"""
from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import and_, event, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models.sprint9_10 import NOTIFICATION_CATEGORIES, NOTIFICATION_SEVERITIES, Notification, NotificationState
from app.models.user import User

logger = logging.getLogger("dronematrx.notifications")

ROLE_RANK = {"OBSERVER": 0, "ANALYST": 1, "OPERATOR": 2, "ADMIN": 3}
_PENDING_KEY = "dmx_pending_notifications"


class _Dispatcher:
    """Bridges sync request/worker threads to the event loop that owns the sockets."""

    def __init__(self) -> None:
        self.loop: asyncio.AbstractEventLoop | None = None
        self.connections = None
        self.sent = 0

    def bind(self, loop: asyncio.AbstractEventLoop, connections) -> None:
        self.loop, self.connections = loop, connections

    def deliver(self, view: dict, organization_id: str, user_id: str | None, min_role: str | None) -> None:
        if self.loop is None or self.connections is None or self.loop.is_closed():
            return
        roles = None if not min_role else frozenset(r for r, k in ROLE_RANK.items() if k >= ROLE_RANK.get(min_role, 0))
        payload = {"type": "notification", "data": view}

        def _go() -> None:
            asyncio.ensure_future(self.connections.broadcast_json(payload, organization_id=organization_id, user_id=user_id, roles=roles))
        self.sent += 1
        self.loop.call_soon_threadsafe(_go)

    def revoke_user(self, user_id: str) -> None:
        """Close the user's open WebSockets (call after the token_version bump is committed)."""
        if self.loop is None or self.connections is None or self.loop.is_closed():
            return

        def _go() -> None:
            asyncio.ensure_future(self.connections.close_user(user_id))
        self.loop.call_soon_threadsafe(_go)


dispatcher = _Dispatcher()


def view(n: Notification, state: NotificationState | None = None) -> dict[str, Any]:
    return {
        "id": str(n.id), "category": n.category, "severity": n.severity, "title": n.title, "body": n.body,
        "drone_id": str(n.drone_id) if n.drone_id else None, "mission_id": str(n.mission_id) if n.mission_id else None,
        "source": n.source, "details": n.details or {}, "created_at": n.created_at.isoformat() if n.created_at else None,
        "personal": n.user_id is not None,
        "read": bool(state and state.read_at), "archived": bool(state and state.archived_at),
    }


def notify(db: Session, organization_id: uuid.UUID, category: str, severity: str, title: str, body: str = "", *,
           dedupe_key: str, user_id: uuid.UUID | None = None, drone_id: uuid.UUID | None = None,
           mission_id: uuid.UUID | None = None, source: str = "system", details: dict | None = None,
           min_role: str | None = None) -> Notification | None:
    """Insert (idempotently) and schedule delivery after commit. Returns None for a duplicate."""
    assert category in NOTIFICATION_CATEGORIES, category
    assert severity in NOTIFICATION_SEVERITIES, severity
    now = datetime.now(timezone.utc)
    stmt = insert(Notification).values(
        id=uuid.uuid4(), organization_id=organization_id, user_id=user_id, category=category, severity=severity,
        title=title[:200], body=body[:4000], drone_id=drone_id, mission_id=mission_id, source=source,
        dedupe_key=dedupe_key[:160], details=details or {}, min_role=min_role, created_at=now,
    ).on_conflict_do_nothing(constraint="uq_notification_dedupe").returning(Notification.id)
    new_id = db.execute(stmt).scalar_one_or_none()
    if new_id is None:
        return None
    n = db.get(Notification, new_id)
    tx = db.get_nested_transaction() or db.get_transaction()
    db.info.setdefault(_PENDING_KEY, []).append((tx, (view(n), str(organization_id), str(user_id) if user_id else None, min_role)))
    return n


@event.listens_for(Session, "after_commit")
def _deliver_after_commit(session: Session) -> None:
    pending = session.info.pop(_PENDING_KEY, None)
    for tx, item in pending or ():
        try:
            dispatcher.deliver(*item)
        except Exception:  # noqa: BLE001 - delivery is best effort; the row is already stored
            logger.exception("notification delivery failed")


def _within(tx, ancestor) -> bool:
    while tx is not None:
        if tx is ancestor:
            return True
        tx = tx.parent
    return False


@event.listens_for(Session, "after_soft_rollback")
def _drop_rolled_back(session: Session, previous_transaction) -> None:
    """Covers full rollbacks and savepoint rollbacks: a notification created inside
    the rolled-back (sub)transaction is never pushed."""
    pending = session.info.get(_PENDING_KEY)
    if pending:
        session.info[_PENDING_KEY] = [(tx, item) for tx, item in pending if not _within(tx, previous_transaction)]


# ------------------------------------------------------------------ queries

def _visible(user: User):
    allowed = [r for r, k in ROLE_RANK.items() if k <= ROLE_RANK.get(user.role, 0)]
    return and_(Notification.organization_id == user.organization_id,
                or_(Notification.user_id.is_(None), Notification.user_id == user.id),
                or_(Notification.min_role.is_(None), Notification.min_role.in_(allowed)))


def list_for(db: Session, user: User, *, category: str | None = None, unread_only: bool = False, include_archived: bool = False,
             start: datetime | None = None, end: datetime | None = None, after: datetime | None = None,
             page: int = 1, page_size: int = 30) -> dict:
    st = NotificationState
    q = (select(Notification, st).outerjoin(st, and_(st.notification_id == Notification.id, st.user_id == user.id))
         .where(_visible(user)))
    if category:
        q = q.where(Notification.category == category)
    if start:
        q = q.where(Notification.created_at >= start)
    if end:
        q = q.where(Notification.created_at <= end)
    if after:
        q = q.where(Notification.created_at > after)
    if unread_only:
        q = q.where(or_(st.read_at.is_(None), st.notification_id.is_(None)))
    if not include_archived:
        q = q.where(or_(st.archived_at.is_(None), st.notification_id.is_(None)))
    total = db.execute(select(func.count()).select_from(q.subquery())).scalar_one()
    rows = db.execute(q.order_by(Notification.created_at.desc(), Notification.id).offset((page - 1) * page_size).limit(page_size)).all()
    return {"items": [view(n, s) for n, s in rows], "total": total, "page": page, "page_size": page_size,
            "unread": unread_count(db, user)}


def unread_count(db: Session, user: User) -> int:
    st = NotificationState
    q = (select(func.count()).select_from(Notification)
         .outerjoin(st, and_(st.notification_id == Notification.id, st.user_id == user.id))
         .where(_visible(user), or_(st.notification_id.is_(None), and_(st.read_at.is_(None), st.archived_at.is_(None)))))
    return db.execute(q).scalar_one()


def _get_visible(db: Session, user: User, nid: uuid.UUID) -> Notification | None:
    return db.execute(select(Notification).where(Notification.id == nid, _visible(user))).scalar_one_or_none()


def _set_state(db: Session, user: User, ids: list[uuid.UUID], *, read: bool | None = None, archived: bool | None = None) -> int:
    now = datetime.now(timezone.utc)
    n = 0
    for nid in ids:
        if _get_visible(db, user, nid) is None:
            continue  # other org / other user: silently ignored, never revealed
        s = db.get(NotificationState, (nid, user.id)) or NotificationState(notification_id=nid, user_id=user.id)
        if read is not None:
            s.read_at = now if read else None
        if archived is not None:
            s.archived_at = now if archived else None
            if archived and s.read_at is None:
                s.read_at = now
        db.add(s)
        n += 1
    db.commit()
    return n


def mark(db: Session, user: User, ids: list[uuid.UUID], read: bool = True) -> int:
    return _set_state(db, user, ids, read=read)


def archive(db: Session, user: User, ids: list[uuid.UUID]) -> int:
    return _set_state(db, user, ids, archived=True)


def mark_all_read(db: Session, user: User) -> int:
    st = NotificationState
    ids = db.execute(select(Notification.id).outerjoin(st, and_(st.notification_id == Notification.id, st.user_id == user.id))
                     .where(_visible(user), or_(st.notification_id.is_(None), st.read_at.is_(None)))).scalars().all()
    return _set_state(db, user, list(ids), read=True)


# ------------------------------------------------------------------ producers

FLIGHT_EVENT_MAP: dict[str, tuple[str, str, str]] = {
    # kind (as emitted by app/services/safety/monitor.py) -> (category, severity, title)
    "geofence_breach": ("geofence", "error", "Geofence breach"),
    "geofence_response": ("geofence", "warning", "Geofence response"),
    "geofence_breach_cleared": ("geofence", "success", "Geofence breach cleared"),
    "geofence_unverifiable": ("geofence", "warning", "Geofence cannot be verified (stale position)"),
    "battery_low": ("battery", "warning", "Low battery"),
    "low_battery": ("battery", "warning", "Low battery"),
    "link_lost": ("connection", "error", "Connection lost"),
    "link_restored": ("connection", "success", "Connection restored"),
    "safe_site_selected": ("drone", "warning", "Diverting to safe landing site"),
    "safe_site_unavailable": ("drone", "error", "No safe landing site available"),
    "safe_site_landed": ("drone", "info", "Landed at safe site"),
    "safety_command": ("drone", "warning", "Automatic safety command"),
    "safety_alert": ("drone", "warning", "Safety alert"),
}


def from_flight_event(db: Session, e) -> Notification | None:
    """Map a persisted flight event to a notification, if it is notification-worthy."""
    spec = FLIGHT_EVENT_MAP.get(e.kind)
    if spec is None and e.severity == "critical":
        spec = ("drone", "error", e.kind.replace("_", " ").capitalize())
    if spec is None:
        return None
    category, severity, title = spec
    if e.severity == "critical" and severity != "success":
        severity = "error"
    return notify(db, e.organization_id, category, severity, title, e.message or "", dedupe_key=f"flight_event:{e.id}",
                  drone_id=e.drone_id, mission_id=e.mission_id, source=e.source,
                  details={"kind": e.kind, "flight_event_id": str(e.id), "response_status": e.response_status})


def from_mission_transition(db: Session, mission, previous: str, target: str, history_marker: str) -> Notification | None:
    if target == "completed":
        cat, sev, title = "mission_complete", "success", f"Mission completed: {mission.name}"
    elif target == "aborted":
        cat, sev, title = "mission_failed", "error", f"Mission aborted: {mission.name}"
    elif target == "active":
        cat, sev, title = "mission", "info", f"Mission started: {mission.name}"
    else:
        return None
    return notify(db, mission.organization_id, cat, sev, title, f"{previous} → {target}",
                  dedupe_key=f"mission:{mission.id}:{target}:{history_marker}", mission_id=mission.id,
                  source="simulation" if getattr(mission, "execution_mode", "live") == "simulation" else "system",
                  details={"from": previous, "to": target})
