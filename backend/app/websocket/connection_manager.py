import asyncio
import json
import logging
from dataclasses import dataclass

from fastapi import WebSocket

logger = logging.getLogger("dronematrx.websocket")
SEND_TIMEOUT_S = 5.0


@dataclass(frozen=True)
class ConnInfo:
    organization_id: str | None
    user_id: str | None = None
    role: str | None = None


class ConnectionManager:
    """Single shared WebSocket fan-out. Each connection remembers the
    organization of the token that opened it so tenant-scoped events
    (mission updates) only reach that organization's clients.

    Several tasks broadcast at once (telemetry, ORCA, comms, mission-control
    events), so sends to one socket are serialized by a per-connection lock.
    A client whose send fails or stalls is *closed*, not just forgotten: a
    forgotten-but-open socket would leave the browser connected to a stream
    that never sends again, with no close event to make it reconnect."""

    def __init__(self):
        self._connections: dict[WebSocket, ConnInfo] = {}
        self._send_locks: dict[WebSocket, asyncio.Lock] = {}
        self._lock = asyncio.Lock()
        self.dropped = 0
        # Called with (payload, organization_id) for every organization-wide broadcast,
        # whether or not a browser is connected (the public stream listens here).
        self.taps: list = []

    async def connect(self, websocket: WebSocket, organization_id: str | None = None, user_id: str | None = None,
                      role: str | None = None) -> None:
        await websocket.accept()
        async with self._lock:
            self._connections[websocket] = ConnInfo(organization_id, user_id, role)
            self._send_locks[websocket] = asyncio.Lock()

    async def disconnect(self, websocket: WebSocket) -> None:
        async with self._lock:
            self._connections.pop(websocket, None)
            self._send_locks.pop(websocket, None)

    async def _send(self, ws: WebSocket, message: str) -> bool:
        lock = self._send_locks.get(ws)
        if lock is None:
            return True  # disconnected meanwhile
        try:
            async with lock:
                await asyncio.wait_for(ws.send_text(message), SEND_TIMEOUT_S)
            return True
        except Exception as exc:  # broken pipe, timeout, closed socket
            logger.warning("websocket send failed (%s): closing the connection so the client reconnects", type(exc).__name__)
            return False

    async def broadcast_json(self, payload: dict, organization_id: str | None = None, *, user_id: str | None = None,
                             roles: set[str] | frozenset[str] | None = None) -> None:
        """Send to every client, or only to `organization_id`'s clients when given;
        optionally only to one user and/or to sockets whose role is in `roles`."""
        if user_id is None and roles is None:
            for tap in self.taps:
                try:
                    tap(payload, organization_id)
                except Exception:  # noqa: BLE001 - a listener must not break the web app's stream
                    logger.exception("broadcast listener failed")
        if not self._connections:
            return
        message = json.dumps(payload, default=str)
        async with self._lock:
            connections = [
                ws for ws, info in self._connections.items()
                if (organization_id is None or info.organization_id == organization_id)
                and (user_id is None or info.user_id == user_id)
                and (roles is None or info.role in roles)
            ]
        results = await asyncio.gather(*(self._send(ws, message) for ws in connections))
        dead = [ws for ws, ok in zip(connections, results) if not ok]
        if dead:
            async with self._lock:
                for ws in dead:
                    self._connections.pop(ws, None)
                    self._send_locks.pop(ws, None)
            self.dropped += len(dead)
            for ws in dead:
                try:
                    await asyncio.wait_for(ws.close(code=1011), 2.0)
                except Exception:
                    pass

    async def close_user(self, user_id: str, code: int = 4401, reason: str = "Session revoked") -> int:
        """Close every socket opened by `user_id` (logout, deactivation, role or password
        change, deletion): a token is checked when the socket opens, so an open socket
        must be closed when the token is revoked. Returns the number of sockets closed."""
        async with self._lock:
            mine = [ws for ws, info in self._connections.items() if info.user_id == user_id]
            for ws in mine:
                self._connections.pop(ws, None)
                self._send_locks.pop(ws, None)
        for ws in mine:
            try:
                await asyncio.wait_for(ws.close(code=code, reason=reason), 2.0)
            except Exception:
                pass
        return len(mine)

    def organizations(self) -> set[str]:
        return {i.organization_id for i in self._connections.values() if i.organization_id}

    @property
    def active_count(self) -> int:
        return len(self._connections)


connection_manager = ConnectionManager()
