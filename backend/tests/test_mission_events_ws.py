"""Mission events are pushed over the existing /ws/telemetry socket and
scoped to the mission's organization."""
import queue
import threading

from tests.conftest import _make_user
from tests.planning_support import fleet, headers_for, run_wizard  # noqa: F401


def _listen(ws, out: queue.Queue, count: int) -> None:
    try:
        for _ in range(count):
            out.put(ws.receive_json())
    except Exception as exc:  # socket closed at teardown
        out.put(exc)


def _token(client, user) -> str:
    return headers_for(client, user)["Authorization"].split(" ", 1)[1]


def test_state_change_and_plan_events_broadcast(client, operator_user, fleet):
    headers = headers_for(client, operator_user)
    mission_id = run_wizard(client, headers, fleet, drones=4)

    received: queue.Queue = queue.Queue()
    with client.websocket_connect(f"/ws/telemetry?token={_token(client, operator_user)}") as ws:
        # 3 mission events + the Sprint 9 "mission failed" notification (same socket)
        listener = threading.Thread(target=_listen, args=(ws, received, 4), daemon=True)
        listener.start()
        client.post(f"/missions/{mission_id}/cbba/allocate", headers=headers)
        client.post(f"/missions/{mission_id}/validate", headers=headers)
        client.post(f"/missions/{mission_id}/transition", headers=headers, json={"target_state": "aborted"})
        listener.join(timeout=5)

    frames = [received.get_nowait() for _ in range(received.qsize())]
    assert all(isinstance(e, dict) for e in frames), frames
    events = [e for e in frames if e["type"] == "mission"]
    notes = [e for e in frames if e["type"] == "notification"]
    assert len(events) + len(notes) == len(frames), frames
    assert all(e["mission_id"] == mission_id for e in events), events
    assert [n["data"]["category"] for n in notes] == ["mission_failed"], notes
    assert notes[0]["data"]["mission_id"] == mission_id
    assert [e["event"] for e in events] == ["mission.plan_updated", "mission.validated", "mission.state_changed"]
    assert events[2]["data"] == {"previous": "validating", "status": "aborted"}


def test_events_do_not_leak_to_other_organizations(client, db, operator_user, fleet):
    from app.models import Organization

    other_org = Organization(name="Elsewhere", slug="elsewhere-org")
    db.add(other_org)
    db.commit()
    outsider = _make_user(db, other_org, "OPERATOR")

    headers = headers_for(client, operator_user)
    mission_id = run_wizard(client, headers, fleet, drones=2)

    received: queue.Queue = queue.Queue()
    with client.websocket_connect(f"/ws/telemetry?token={_token(client, outsider)}") as ws:
        listener = threading.Thread(target=_listen, args=(ws, received, 1), daemon=True)
        listener.start()
        client.post(f"/missions/{mission_id}/transition", headers=headers, json={"target_state": "aborted"})
        listener.join(timeout=1.5)
        assert received.empty(), "outsider received another organization's mission event"


def _until_closed(ws, out: queue.Queue) -> None:
    from starlette.websockets import WebSocketDisconnect

    try:
        while True:
            ws.receive_json()
    except WebSocketDisconnect as exc:
        out.put(exc.code)
    except Exception as exc:  # noqa: BLE001
        out.put(exc)


def test_logout_closes_the_users_open_socket(client, operator_user, admin_user):
    """A token is checked when the socket opens; revoking it (logout) must also close
    sockets that are already open, with 4401, while other users stay connected."""
    headers = headers_for(client, operator_user)
    token = headers["Authorization"].split(" ", 1)[1]
    other = _token(client, admin_user)
    closed: queue.Queue = queue.Queue()
    with client.websocket_connect(f"/ws/telemetry?token={token}") as ws, \
            client.websocket_connect(f"/ws/telemetry?token={other}") as ws_other:
        t = threading.Thread(target=_until_closed, args=(ws, closed), daemon=True)
        t.start()
        assert client.post("/auth/logout", headers=headers).status_code == 204
        t.join(timeout=5)
        assert closed.get_nowait() == 4401
        # the admin's socket is untouched: it still receives a notification for the org
        mission = client.post("/missions", headers=headers_for(client, admin_user), json={"name": "still open"}).json()
        client.post(f"/missions/{mission['id']}/transition", headers=headers_for(client, admin_user), json={"target_state": "aborted"})
        got: queue.Queue = queue.Queue()
        lt = threading.Thread(target=_listen, args=(ws_other, got, 1), daemon=True)
        lt.start()
        lt.join(timeout=5)
        assert isinstance(got.get_nowait(), dict)


def test_deactivation_closes_the_users_open_socket(client, operator_user, admin_user):
    token = _token(client, operator_user)
    closed: queue.Queue = queue.Queue()
    with client.websocket_connect(f"/ws/telemetry?token={token}") as ws:
        t = threading.Thread(target=_until_closed, args=(ws, closed), daemon=True)
        t.start()
        r = client.patch(f"/users/{operator_user.id}", headers=headers_for(client, admin_user), json={"active": False})
        assert r.status_code == 200, r.text
        t.join(timeout=5)
        assert closed.get_nowait() == 4401
    # and it cannot reconnect
    from starlette.websockets import WebSocketDisconnect
    import pytest

    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect(f"/ws/telemetry?token={token}") as ws:
            ws.receive_json()
    assert exc.value.code == 4401
