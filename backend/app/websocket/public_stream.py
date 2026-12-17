"""Fan-out of the public WebSocket API (Sprint 11, /api/v1/stream).

The web app keeps its own socket (/ws/telemetry). This hub serves external
clients: they subscribe to what they need, and a slow client never delays the
others, because every connection has its own bounded queue and writer task.

    TelemetryManager._on_update ----------------> publish_telemetry   (before the web app's 100 ms batching)
    committed rows (services/public_events.py) -> publish_event_soon  (any thread)
    ConnectionManager broadcasts ---------------> on_broadcast        (detections, drone alerts)

Every message carries ``emitted_at``, the moment the backend handed it to the
hub, so that clients can measure the delivery latency themselves.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable

from fastapi import WebSocket

from app.core.config import get_settings
from app.core.logging import log_event
from app.services import public_events

logger = logging.getLogger("dronematrx.stream")

CHANNELS = ("telemetry", "events")
CLOSE_UNAUTHORIZED = 4401
CLOSE_IDLE = 4408
CLOSE_SLOW = 4413
CLOSE_LIMIT = 4429
SEND_TIMEOUT_S = 5.0


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


@dataclass(frozen=True)
class Identity:
    organization_id: str
    user_id: str
    role: str
    key_id: str | None = None
    expires_at: float | None = None  # unix time after which the credential is no longer valid

    @property
    def credential(self) -> str:
        return f"key:{self.key_id}" if self.key_id else f"user:{self.user_id}"


@dataclass(frozen=True)
class Subscription:
    id: str
    channels: frozenset[str]
    scope: str  # fleet | mission | drone
    scope_id: str
    events: frozenset[str] | None = None  # None = every event name

    def view(self) -> dict:
        return {"subscription_id": self.id, "channels": sorted(self.channels), f"{self.scope}_id": self.scope_id,
                "events": sorted(self.events) if self.events else None}

    def matches(self, channel: str, msg: dict) -> bool:
        if channel not in self.channels:
            return False
        if channel == "events" and self.events is not None and msg["event"] not in self.events:
            return False
        return self.scope == "fleet" or msg.get(f"{self.scope}_id") == self.scope_id


@dataclass(eq=False)
class Client:
    ws: WebSocket
    identity: Identity
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    subs: dict[str, Subscription] = field(default_factory=dict)
    queue: deque = field(default_factory=deque)  # (channel or None, text after '{')
    wake: asyncio.Event = field(default_factory=asyncio.Event)
    last_seen: float = field(default_factory=time.monotonic)
    last_ping: float = field(default_factory=time.monotonic)
    seq: int = 0
    dropped: int = 0
    closing: bool = False
    writer: asyncio.Task | None = None


class StreamHub:
    def __init__(self) -> None:
        self.clients: dict[str, set[Client]] = defaultdict(set)  # organization -> clients
        self.loop: asyncio.AbstractEventLoop | None = None
        self.session_factory: Callable | None = None
        self.stats = {"telemetry": 0, "events": 0, "sent": 0, "dropped": 0, "closed_idle": 0, "closed_slow": 0}
        self._tasks: list[asyncio.Task] = []
        self._missions: dict[str, str] = {}  # drone -> its live mission
        self._missions_dirty = asyncio.Event()
        self._frames: dict[str, tuple[str, float]] = {}  # drone -> (organization, monotonic time of the last frame)
        self._offline: set[str] = set()

    # -------------------------------------------------------------- lifecycle

    async def start(self, session_factory: Callable) -> None:
        self.loop, self.session_factory = asyncio.get_running_loop(), session_factory
        self._missions_dirty = asyncio.Event()
        self._frames.clear()
        self._offline.clear()
        self._tasks = [self.loop.create_task(self._housekeeping()), self.loop.create_task(self._refresh_missions())]

    async def stop(self) -> None:
        for t in self._tasks:
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks = []
        for c in self.all():
            await self.close(c, 1001, "Server is shutting down")
        self.loop = None

    def all(self) -> list[Client]:
        return [c for cs in self.clients.values() for c in cs]

    # ------------------------------------------------------------ connections

    def refuse_reason(self, ident: Identity) -> str | None:
        s = get_settings()
        mine = self.clients.get(ident.organization_id, ())
        if len(mine) >= s.STREAM_MAX_CONNECTIONS_PER_ORG:
            return "Too many open streams for this organization"
        if sum(c.identity.credential == ident.credential for c in mine) >= s.STREAM_MAX_CONNECTIONS_PER_CREDENTIAL:
            return "Too many open streams for this credential"
        return None

    def add(self, ws: WebSocket, ident: Identity) -> Client:
        c = Client(ws, ident)
        self.clients[ident.organization_id].add(c)
        c.writer = asyncio.get_running_loop().create_task(self._write(c))
        log_event(logger, "stream.connected", client=c.id, org=ident.organization_id, credential=ident.credential)
        return c

    def remove(self, c: Client) -> None:
        cs = self.clients.get(c.identity.organization_id)
        if cs is not None and c in cs:
            cs.discard(c)
            if not cs:
                del self.clients[c.identity.organization_id]
            log_event(logger, "stream.disconnected", client=c.id, sent=c.seq, dropped=c.dropped)
        if c.writer is not None and c.writer is not asyncio.current_task():
            c.writer.cancel()

    async def close(self, c: Client, code: int, reason: str) -> None:
        if c.closing:
            return
        c.closing = True
        self.remove(c)
        try:
            await asyncio.wait_for(c.ws.close(code=code, reason=reason), 2.0)
        except Exception:  # noqa: BLE001 - already gone
            pass

    async def close_where(self, *, user_id: str | None = None, key_id: str | None = None) -> int:
        """Close every stream of a revoked user (including the keys acting for them) or of a revoked key."""
        hit = [c for c in self.all() if (user_id is not None and c.identity.user_id == user_id)
               or (key_id is not None and c.identity.key_id == key_id)]
        for c in hit:
            await self.close(c, CLOSE_UNAUTHORIZED, "Credential revoked")
        return len(hit)

    def close_soon(self, *, key_id: str) -> None:
        self._on_loop(lambda: asyncio.ensure_future(self.close_where(key_id=key_id)))

    # ---------------------------------------------------------------- sending

    def reply(self, c: Client, msg: dict) -> None:
        """Control message to one client; never dropped."""
        self._enqueue(c, None, json.dumps({**msg, "sent_at": now_iso()}, default=str)[1:])

    def _enqueue(self, c: Client, channel: str | None, body: str) -> None:
        if c.closing:
            return
        limit = get_settings().STREAM_QUEUE_MAX
        if len(c.queue) >= limit:
            # Old telemetry is worthless once newer frames exist; events are not.
            i = next((i for i, (ch, _) in enumerate(c.queue) if ch == "telemetry"), None)
            if i is not None:
                del c.queue[i]
                c.dropped += 1
                self.stats["dropped"] += 1
            else:
                self.stats["closed_slow"] += 1
                asyncio.ensure_future(self.close(c, CLOSE_SLOW, "Client is too slow; reconnect"))
                return
        c.queue.append((channel, body))
        c.wake.set()

    async def _write(self, c: Client) -> None:
        try:
            while True:
                while c.queue:
                    _, body = c.queue.popleft()
                    c.seq += 1
                    await asyncio.wait_for(c.ws.send_text(f'{{"seq":{c.seq},{body}'), SEND_TIMEOUT_S)
                    self.stats["sent"] += 1
                c.wake.clear()
                await c.wake.wait()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - broken pipe, timeout, closed socket
            log_event(logger, "stream.send_failed", logging.WARNING, client=c.id, error=type(exc).__name__)
            await self.close(c, 1011, "Send failed")

    def _publish(self, org_id: str, channel: str, msg: dict) -> None:
        clients = self.clients.get(org_id)
        if not clients:
            return
        text: str | None = None
        for c in list(clients):
            ids = [s.id for s in c.subs.values() if s.matches(channel, msg)]
            if ids:
                if text is None:  # serialized once, however many clients receive it
                    text = json.dumps(msg, default=str)[1:]
                self._enqueue(c, channel, f'"subscriptions":{json.dumps(ids)},{text}')

    # -------------------------------------------------------------- telemetry

    def publish_telemetry(self, org_id: str, u: Any) -> None:
        """One frame of one drone (TelemetryUpdate), called on the event loop."""
        did = str(u.drone_id)
        self._frames[did] = (org_id, time.monotonic())
        if did in self._offline:
            self._offline.discard(did)
            self.publish_event(org_id, public_events.make("drone.connected", drone_id=did, mission_id=self._missions.get(did),
                                                          message=f"{u.name or did} is sending telemetry again"))
        self.stats["telemetry"] += 1
        if org_id not in self.clients:
            return
        mission_id = self._missions.get(did)
        self._publish(org_id, "telemetry", {
            "type": "telemetry", "emitted_at": now_iso(), "fleet_id": org_id, "mission_id": mission_id, "drone_id": did,
            "data": {"latitude": u.latitude, "longitude": u.longitude, "altitude": u.altitude, "ground_speed": u.speed, "heading": u.heading,
                     "battery": u.battery, "flight_mode": u.flight_mode, "armed": u.armed, "gps_status": u.gps_status, "status": u.status,
                     "connection_status": "connected", "link_type": u.link_type, "link_quality": u.link_quality,
                     "timestamp": public_events.iso(u.timestamp)}})

    # ----------------------------------------------------------------- events

    def publish_event(self, org_id: str, ev: dict) -> None:
        self.stats["events"] += 1
        if ev["event"].startswith("mission."):
            self._missions_dirty.set()
        self._publish(org_id, "events", {"type": "event", "emitted_at": ev.pop("_emitted_at", None) or now_iso(), "fleet_id": org_id, **ev})

    def publish_event_soon(self, org_id: str, ev: dict) -> None:
        """From any thread; emitted_at is the moment of this call."""
        ev["_emitted_at"] = now_iso()
        self._on_loop(lambda: self.publish_event(org_id, ev))

    def on_broadcast(self, payload: dict, org_id: str | None) -> None:
        if org_id is None or payload.get("type") not in ("detection", "drone_alert"):
            return
        ev = public_events.from_broadcast(payload)
        if ev is not None:
            self.publish_event(org_id, ev)

    def _on_loop(self, fn: Callable[[], Any]) -> None:
        if self.loop is not None and not self.loop.is_closed():
            self.loop.call_soon_threadsafe(fn)

    # ----------------------------------------------------------- housekeeping

    async def _housekeeping(self) -> None:
        while True:
            await asyncio.sleep(min(1.0, get_settings().STREAM_PING_INTERVAL_S))
            try:
                await self.tick()
            except Exception:  # noqa: BLE001
                logger.exception("stream housekeeping failed")

    async def tick(self) -> None:
        s, now = get_settings(), time.monotonic()
        for c in self.all():
            if c.identity.expires_at is not None and time.time() >= c.identity.expires_at:
                await self.close(c, CLOSE_UNAUTHORIZED, "Credential expired")
            elif now - c.last_seen > s.STREAM_IDLE_TIMEOUT_S:
                self.stats["closed_idle"] += 1
                await self.close(c, CLOSE_IDLE, "No heartbeat from the client")
            elif now - c.last_ping >= s.STREAM_PING_INTERVAL_S:
                c.last_ping = now
                self.reply(c, {"type": "ping"})
        for did, (org_id, seen) in self._frames.items():
            if did not in self._offline and now - seen > s.MC_TELEMETRY_STALE_S:
                self._offline.add(did)
                self.publish_event(org_id, public_events.make(
                    "drone.disconnected", drone_id=did, mission_id=self._missions.get(did), severity="warning",
                    message=f"No telemetry for {now - seen:.0f} s", data={"stale_after_s": s.MC_TELEMETRY_STALE_S}))

    async def _refresh_missions(self) -> None:
        """drone -> mission, from the current plans; at once after a mission event, else every 5 s while someone listens."""
        while True:
            try:
                await asyncio.wait_for(self._missions_dirty.wait(), 5.0)
            except asyncio.TimeoutError:
                pass
            self._missions_dirty.clear()
            orgs = list(self.clients)
            if not orgs:
                continue
            try:
                self._missions = await asyncio.to_thread(self._load_missions, orgs)
            except Exception:  # noqa: BLE001 - keep the last good map
                logger.exception("mission map refresh failed")

    def _load_missions(self, orgs: list[str]) -> dict[str, str]:
        from app.services.mission_control.fleet import mission_assignments
        with self.session_factory() as db:
            return {d: m["mission_id"] for o in orgs for d, m in mission_assignments(db, uuid.UUID(o)).items()}

    def refresh_missions_soon(self) -> None:
        self._missions_dirty.set()


hub = StreamHub()
