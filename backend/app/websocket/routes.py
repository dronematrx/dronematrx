import uuid

import jwt
from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.core.security import decode_token
from app.db.session import get_db
from app.models.user import User
from app.websocket.connection_manager import connection_manager

router = APIRouter()


@router.websocket("/ws/telemetry")
async def telemetry_ws(websocket: WebSocket, token: str | None = None) -> None:
    """Broadcast-only telemetry stream. Auth token is passed as a query param
    (?token=...) since browser WebSocket clients cannot set an Authorization
    header. Abstract enough that a future MAVLink/NATS-backed TelemetryManager
    can feed this same endpoint without any client-side changes.
    """
    if token is None:
        await websocket.close(code=4401, reason="Missing auth token")
        return

    try:
        claims = decode_token(token)
    except jwt.PyJWTError:
        await websocket.close(code=4401, reason="Invalid or expired token")
        return

    # The token alone is not enough: the user must still exist, be active and the
    # token must not have been revoked (logout / role change / deactivation).
    if claims.get("type") != "access":
        await websocket.close(code=4401, reason="Invalid token type")
        return
    # Short-lived session (honours dependency overrides, e.g. the test database).
    gen = websocket.app.dependency_overrides.get(get_db, get_db)()
    db = next(gen)
    try:
        try:
            user = db.get(User, uuid.UUID(str(claims.get("sub"))))
        except ValueError:
            user = None
        ok = user is not None and user.active and int(claims.get("tv", 0)) == (user.token_version or 0)
        if ok:
            org_id, user_id, role = str(user.organization_id), str(user.id), user.role
    finally:
        gen.close()
    if not ok:
        await websocket.close(code=4401, reason="Session revoked")
        return

    # Same socket also carries tenant-scoped mission events ({"type": "mission"}) and
    # notifications ({"type": "notification"}), scoped by organization, user and role.
    await connection_manager.connect(websocket, org_id, user_id, role)
    try:
        while True:
            # Clients don't need to send anything; we just keep the socket
            # open and drop it if the client goes away.
            await websocket.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        await connection_manager.disconnect(websocket)
