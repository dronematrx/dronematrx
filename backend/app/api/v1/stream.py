"""Public WebSocket: ws(s)://<host>/api/v1/stream

Authentication: an ``X-API-Key`` or ``Authorization: Bearer`` header, or, for
browsers (which cannot set headers), a first message ``{"action": "auth", ...}``.
Credentials are never accepted in the URL, where they would end up in logs.
"""
from __future__ import annotations

import asyncio
import json
import time
import uuid

import jwt
from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.api.v1.deps import resolve
from app.api.v1.errors import PublicError
from app.core.config import get_settings
from app.core.permissions import has_permission
from app.core.rate_limit import SlidingWindowLimiter
from app.db.session import get_db
from app.repositories.drone_repository import DroneRepository
from app.repositories.mission_repository import MissionRepository
from app.services import api_keys
from app.services.public_events import EVENT_NAMES
from app.websocket.public_stream import CHANNELS, CLOSE_LIMIT, CLOSE_UNAUTHORIZED, Client, Identity, Subscription, hub

router = APIRouter()
MAX_MESSAGE_CHARS = 8192
MESSAGES_PER_MIN = 120
PERMISSION = {"telemetry": "fleet.view", "events": "missions.view"}


def _with_db(ws: WebSocket, fn):
    """A short session that is not held for the life of the socket (honours the test override)."""
    gen = ws.app.dependency_overrides.get(get_db, get_db)()
    try:
        return fn(next(gen))
    finally:
        gen.close()


def _identify(ws: WebSocket, api_key: str | None, bearer: str | None) -> Identity:
    ip = ws.client.host if ws.client else None

    def work(db) -> Identity:
        p = resolve(db, ip, api_key, bearer)
        if p.api_key is not None:
            expires = p.api_key.expires_at.timestamp() if p.api_key.expires_at else None
            ident = Identity(str(p.organization_id), str(p.user.id), p.role, str(p.api_key.id), expires)
            api_keys.touch(db, p.api_key, ip)
            return ident
        claims = jwt.decode(bearer, options={"verify_signature": False})  # already verified by resolve()
        return Identity(str(p.organization_id), str(p.user.id), p.role, None, claims.get("exp"))
    return _with_db(ws, work)


class BadMessage(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


def _parse(text: str) -> dict:
    if len(text) > MAX_MESSAGE_CHARS:
        raise BadMessage("TOO_LARGE", f"Messages are limited to {MAX_MESSAGE_CHARS} characters")
    try:
        m = json.loads(text)
    except ValueError:
        m = None
    if not isinstance(m, dict):
        raise BadMessage("INVALID_MESSAGE", "Send a JSON object")
    return m


def _subscription(ws: WebSocket, ident: Identity, m: dict) -> Subscription:
    channels = m.get("channels")
    if not isinstance(channels, list) or not channels or any(c not in CHANNELS for c in channels):
        raise BadMessage("INVALID_CHANNELS", f"channels must be a list with one or more of: {', '.join(CHANNELS)}")
    for c in channels:
        if not has_permission(ident.role, PERMISSION[c]):
            raise BadMessage("FORBIDDEN", f"Role {ident.role} cannot subscribe to {c}")
    events = m.get("events")
    if events is not None and (not isinstance(events, list) or not events or any(not isinstance(e, str) or e not in EVENT_NAMES for e in events)):
        raise BadMessage("INVALID_EVENTS", "events must be a list of known event names")
    scopes = [(s, m[f"{s}_id"]) for s in ("fleet", "mission", "drone") if m.get(f"{s}_id") is not None]
    if len(scopes) > 1:
        raise BadMessage("INVALID_SCOPE", "Give one of fleet_id, mission_id or drone_id")
    scope, raw = scopes[0] if scopes else ("fleet", ident.organization_id)
    try:
        rid = uuid.UUID(str(raw))
    except ValueError:
        raise BadMessage("INVALID_SCOPE", f"{scope}_id is not a valid id") from None
    org = uuid.UUID(ident.organization_id)
    if scope == "fleet":
        found = rid == org
    else:
        repo = MissionRepository if scope == "mission" else DroneRepository
        found = _with_db(ws, lambda db: repo(db).get(rid, org) is not None)
    if not found:  # same answer for "does not exist" and "belongs to someone else"
        raise BadMessage("NOT_FOUND", f"{scope.capitalize()} not found")
    return Subscription(uuid.uuid4().hex[:12], frozenset(channels), scope, str(rid), frozenset(events) if events else None)


async def _handle(ws: WebSocket, c: Client, m: dict, ref: str | int | None) -> None:
    action = m.get("action")
    if action == "pong":
        return
    if action == "ping":
        hub.reply(c, {"type": "pong", "id": ref})
    elif action == "subscribe":
        limit = get_settings().STREAM_MAX_SUBSCRIPTIONS
        if len(c.subs) >= limit:
            raise BadMessage("TOO_MANY_SUBSCRIPTIONS", f"At most {limit} subscriptions per connection")
        sub = await asyncio.to_thread(_subscription, ws, c.identity, m)
        hub.reply(c, {"type": "subscribed", "id": ref, **sub.view()})  # queued before any message of the subscription
        c.subs[sub.id] = sub
        hub.refresh_missions_soon()
    elif action == "unsubscribe":
        sid = str(m.get("subscription_id"))
        if c.subs.pop(sid, None) is None:
            raise BadMessage("NOT_FOUND", "Subscription not found")
        hub.reply(c, {"type": "unsubscribed", "id": ref, "subscription_id": sid})
    else:
        raise BadMessage("UNKNOWN_ACTION", "action must be subscribe, unsubscribe, ping or pong")


async def _authenticate(ws: WebSocket) -> Identity | None:
    """The caller's identity, or None after the socket was closed with a reason."""
    s, auth = get_settings(), ws.headers.get("authorization", "")
    key, bearer = ws.headers.get("x-api-key"), auth[7:].strip() if auth.lower().startswith("bearer ") else None
    if not key and not bearer:
        try:
            first = _parse(await asyncio.wait_for(ws.receive_text(), s.STREAM_AUTH_TIMEOUT_S))
        except (asyncio.TimeoutError, BadMessage, KeyError):
            first = {}
        if first.get("action") != "auth":
            await ws.close(CLOSE_UNAUTHORIZED, "Authenticate first")
            return None
        key, bearer = (str(first[k]) if first.get(k) else None for k in ("api_key", "token"))
    try:
        ident = await asyncio.to_thread(_identify, ws, key, bearer)
    except PublicError as exc:
        await ws.close(CLOSE_LIMIT if exc.status == 429 else CLOSE_UNAUTHORIZED, exc.message[:120])
        return None
    refused = hub.refuse_reason(ident)
    if refused:
        await ws.close(CLOSE_LIMIT, refused)
        return None
    return ident


@router.websocket("/stream")
async def stream(ws: WebSocket) -> None:
    await ws.accept()
    try:
        ident = await _authenticate(ws)
    except WebSocketDisconnect:
        return
    if ident is None:
        return
    s = get_settings()
    c = hub.add(ws, ident)
    inbound = SlidingWindowLimiter(MESSAGES_PER_MIN, 60)
    hub.reply(c, {"type": "welcome", "connection_id": c.id, "fleet_id": ident.organization_id, "role": ident.role,
                  "ping_interval_s": s.STREAM_PING_INTERVAL_S, "idle_timeout_s": s.STREAM_IDLE_TIMEOUT_S})
    try:
        while True:
            text = await ws.receive_text()
            c.last_seen = time.monotonic()
            if not inbound.take("in")[0]:
                await hub.close(c, CLOSE_LIMIT, "Too many messages")
                return
            ref = None
            try:
                m = _parse(text)
                ref = m.get("id") if isinstance(m.get("id"), (str, int)) else None
                await _handle(ws, c, m, ref)
            except BadMessage as exc:
                hub.reply(c, {"type": "error", "id": ref, "code": exc.code, "message": exc.message})
    except (WebSocketDisconnect, RuntimeError, KeyError):  # closed by either side; KeyError: a binary frame
        pass
    finally:
        await hub.close(c, 1000, "")
