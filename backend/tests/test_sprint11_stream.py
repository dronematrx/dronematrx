"""Sprint 11: public WebSocket /api/v1/stream, and delivery only after a real commit."""
from __future__ import annotations

import time
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from starlette.websockets import WebSocketDisconnect

from app.core.config import get_settings
from app.db.after_commit import after_commit
from app.models import Mission
from app.models.sprint7_8 import FlightEvent
from app.services import flight_events, notifications
from app.services.mission_state_service import MissionStateService
from app.services.public_events import EVENT_NAMES
from app.websocket.public_stream import hub
from tests.conftest import auth_headers
from tests.s11_support import V1, make_key, other_org_admin, update
from tests.s78_support import make_drone, session_factory_for

URL = f"{V1}/stream"


@pytest.fixture()
def key(db, admin_user):
    return make_key(db, admin_user, "OBSERVER")


def recv(ws, *types, skip=("ping",)):
    """Next message, ignoring pings; asserts its type."""
    while True:
        m = ws.receive_json()
        if m["type"] in skip:
            continue
        assert not types or m["type"] in types, m
        return m


def opened(ws):
    return recv(ws, "welcome")


def subscribe(ws, **body):
    ws.send_json({"action": "subscribe", "id": "s", "channels": ["telemetry", "events"], **body})
    return recv(ws, "subscribed")


def push(client, org, u):
    client.portal.call(hub.publish_telemetry, str(org.id), u)


def closed_with(ws):
    with pytest.raises(WebSocketDisconnect) as e:
        while True:
            ws.receive_json()
    return e.value.code


# --------------------------------------------------------- authentication

def test_header_key_and_jwt_and_first_message(client, key, admin_user):
    _, h = key
    token = auth_headers(client, admin_user.email)
    for headers, first in ((h, None), ({"Authorization": f"Bearer {h['X-API-Key']}"}, None), (token, None),
                           ({}, {"action": "auth", "api_key": h["X-API-Key"]}), ({}, {"action": "auth", "token": token["Authorization"][7:]})):
        with client.websocket_connect(URL, headers=headers) as ws:
            if first:
                ws.send_json(first)
            w = opened(ws)
            assert w["seq"] == 1 and w["fleet_id"] == str(admin_user.organization_id) and w["ping_interval_s"] == 20 and w["sent_at"].endswith("Z")


def test_refused_connections(client, db, key, admin_user, monkeypatch):
    k, h = key
    monkeypatch.setattr(get_settings(), "STREAM_AUTH_TIMEOUT_S", 0.3)
    with client.websocket_connect(URL, headers={"X-API-Key": "dmx_00000000_wrong"}) as ws:
        assert closed_with(ws) == 4401
    with client.websocket_connect(URL) as ws:  # says nothing
        assert closed_with(ws) == 4401
    with client.websocket_connect(URL) as ws:
        ws.send_json({"action": "subscribe", "channels": ["telemetry"]})
        assert closed_with(ws) == 4401
    with client.websocket_connect(f"{URL}?api_key={h['X-API-Key']}") as ws:  # a credential in the URL is ignored
        assert closed_with(ws) == 4401
    k.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db.commit()
    with client.websocket_connect(URL, headers=h) as ws:
        assert closed_with(ws) == 4401


def test_connection_limit_per_credential(client, key, monkeypatch):
    monkeypatch.setattr(get_settings(), "STREAM_MAX_CONNECTIONS_PER_CREDENTIAL", 1)
    with client.websocket_connect(URL, headers=key[1]) as a:
        opened(a)
        with client.websocket_connect(URL, headers=key[1]) as b:
            assert closed_with(b) == 4429
    time.sleep(0.1)
    with client.websocket_connect(URL, headers=key[1]) as c:  # the slot is free again
        opened(c)


# -------------------------------------------------------------- telemetry

def test_telemetry_of_several_drones_to_several_clients(client, db, organization, admin_user, key):
    d1, d2, d3 = (make_drone(db, organization, f"D{i}") for i in range(3))
    _, h2 = make_key(db, admin_user, "ANALYST")
    with client.websocket_connect(URL, headers=key[1]) as all_, client.websocket_connect(URL, headers=h2) as one:
        opened(all_), opened(one)
        s_all = subscribe(all_, channels=["telemetry"])
        assert s_all["fleet_id"] == str(organization.id) and s_all["id"] == "s"
        s_one = subscribe(one, channels=["telemetry"], drone_id=str(d2.id))
        for i, d in enumerate((d1, d2, d3, d2)):
            push(client, organization, update(d, latitude=23.0 + i))
        got = [recv(all_, "telemetry") for _ in range(4)]
        assert [m["drone_id"] for m in got] == [str(d.id) for d in (d1, d2, d3, d2)]
        assert [m["seq"] for m in got] == [3, 4, 5, 6]  # welcome, subscribed, then without a gap
        assert all(m["subscriptions"] == [s_all["subscription_id"]] for m in got)
        mine = [recv(one, "telemetry") for _ in range(2)]
        assert [m["data"]["latitude"] for m in mine] == [24.0, 26.0] and mine[0]["subscriptions"] == [s_one["subscription_id"]]
        assert set(got[0]["data"]) == {"latitude", "longitude", "altitude", "ground_speed", "heading", "battery", "flight_mode", "armed", "gps_status",
                                       "status", "connection_status", "link_type", "link_quality", "timestamp"}
        assert got[0]["fleet_id"] == str(organization.id) and got[0]["emitted_at"].endswith("Z") and got[0]["mission_id"] is None


def test_the_telemetry_manager_feeds_the_stream(client, db, organization, key, sample_drone):
    """From the provider callback, not from the hub: proves the wiring."""
    from app.schemas.telemetry import TelemetryUpdate
    from app.services.telemetry.manager import TelemetryManager
    from app.websocket.connection_manager import connection_manager
    tm = TelemetryManager(None, connection_manager, session_factory_for(db))
    tm._persist = lambda u: None
    tm.org_index.set(sample_drone.id, organization.id)
    with client.websocket_connect(URL, headers=key[1]) as ws:
        opened(ws)
        subscribe(ws, channels=["telemetry"])
        u = update(sample_drone, drone_id=str(sample_drone.id))
        client.portal.call(tm._on_update, TelemetryUpdate(**vars(u)))
        got = recv(ws, "telemetry")
        assert got["drone_id"] == str(sample_drone.id) and got["data"]["ground_speed"] == 5.0


def test_mission_scope(client, db, organization, key):
    d1, d2 = make_drone(db, organization, "M1"), make_drone(db, organization, "M2")
    m = Mission(organization_id=organization.id, name="scoped", mission_type="SAR", status="active")
    db.add(m)
    db.commit()
    with client.websocket_connect(URL, headers=key[1]) as ws:
        opened(ws)
        assert subscribe(ws, mission_id=str(m.id))["mission_id"] == str(m.id)
        time.sleep(0.2)  # let the hub's own refresh (which reads the development database) pass
        hub._missions = {str(d1.id): str(m.id)}
        push(client, organization, update(d2))
        push(client, organization, update(d1))
        t = recv(ws, "telemetry")
        assert (t["drone_id"], t["mission_id"]) == (str(d1.id), str(m.id))


# ----------------------------------------------------------------- events

def test_mission_and_alert_events(client, db, organization, admin_user, key, monkeypatch):
    monkeypatch.setattr("app.services.mission_planning_service.MissionPlanningService.readiness_checks", lambda *a, **k: [])  # no plan needed here
    d = make_drone(db, organization, "EV-1")
    with client.websocket_connect(URL, headers=key[1]) as ws:
        opened(ws)
        subscribe(ws, channels=["events"])
        m = Mission(organization_id=organization.id, name="Live", mission_type="SAR", status="armed", validation_report={"passed": True})
        db.add(m)
        db.commit()
        e = recv(ws, "event")
        assert (e["event"], e["mission_id"], e["data"]["name"]) == ("mission.created", str(m.id), "Live")
        st = MissionStateService(db)
        st.transition(m, "active", admin_user, "go")
        e = recv(ws, "event")
        assert e["event"] == "mission.started" and e["data"]["previous_status"] == "armed"
        for kind, name in (("low_battery", "battery.warning"), ("geofence_breach", "geofence.violation"), ("mission_paused", "mission.paused"),
                           ("mission_resumed", "mission.resumed")):
            flight_events.record(db, organization.id, kind, f"{kind} happened", drone=d, mission_id=m.id)
            e = recv(ws, "event")
            assert (e["event"], e["drone_id"], e["mission_id"]) == (name, str(d.id), str(m.id))
        st.transition(m, "completed", admin_user, "done")
        assert recv(ws, "event")["event"] == "mission.completed"
        client.portal.call(hub.on_broadcast, {"type": "detection", "data": {
            "id": str(uuid.uuid4()), "inferred_at": datetime.now(timezone.utc).isoformat(), "label": "person", "confidence": 0.9, "drone_id": str(d.id)}},
            str(organization.id))
        e = recv(ws, "event")
        assert e["event"] == "detection.created" and set(e) == {"seq", "subscriptions", "type", "emitted_at", "fleet_id", "event", "id", "occurred_at",
                                                               "mission_id", "drone_id", "severity", "message", "source", "data"}


def test_abort_by_a_user_and_by_the_platform(client, db, organization, admin_user, key):
    with client.websocket_connect(URL, headers=key[1]) as ws:
        opened(ws)
        subscribe(ws, channels=["events"], events=["mission.cancelled", "mission.failed"])  # filter: nothing else arrives
        for user, name in ((admin_user, "mission.cancelled"), (None, "mission.failed")):
            m = Mission(organization_id=organization.id, name="x", mission_type="SAR", status="active")
            db.add(m)
            db.commit()
            MissionStateService(db).transition(m, "aborted", user, "stop")
            assert recv(ws, "event")["event"] == name


def test_drone_connected_and_disconnected(client, db, organization, key, monkeypatch):
    d = make_drone(db, organization, "GAP")
    with client.websocket_connect(URL, headers=key[1]) as ws:
        opened(ws)
        subscribe(ws, channels=["events"])
        push(client, organization, update(d))
        hub._frames[str(d.id)] = (str(organization.id), time.monotonic() - 30)
        client.portal.call(hub.tick)
        e = recv(ws, "event")
        assert (e["event"], e["drone_id"], e["severity"]) == ("drone.disconnected", str(d.id), "warning")
        client.portal.call(hub.tick)  # announced once
        push(client, organization, update(d))
        assert recv(ws, "event")["event"] == "drone.connected"


def test_nothing_is_announced_before_the_commit_or_after_a_rollback(db, organization, monkeypatch):
    out = []
    monkeypatch.setattr(hub, "publish_event_soon", lambda org, ev: out.append(ev["event"]))

    def add(name):
        db.add(Mission(organization_id=organization.id, name=name, mission_type="SAR"))
        db.flush()
    add("rolled back")
    assert out == []
    db.rollback()
    assert out == []


def test_savepoint_release_is_not_a_commit(engine, monkeypatch):
    """SQLAlchemy fires after_commit for a savepoint too; Sprint 9 notifications were pushed too early because of it."""
    from sqlalchemy import text
    from sqlalchemy.orm import Session
    ran = []
    with Session(engine) as s:
        with s.begin_nested():
            s.execute(text("select 1"))
            after_commit(s, lambda: ran.append("a"))
        assert ran == []
        s.commit()
        assert ran == ["a"]
        with s.begin_nested():
            after_commit(s, lambda: ran.append("b"))
        s.rollback()  # the released savepoint is undone with the outer transaction
        s.execute(text("select 1"))
        s.commit()
        assert ran == ["a"]
        try:
            with s.begin_nested():
                after_commit(s, lambda: ran.append("c"))
                raise ValueError
        except ValueError:
            pass
        after_commit(s, lambda: ran.append("d"))
        s.commit()
        assert ran == ["a", "d"]
    assert notifications.after_commit is after_commit


# ---------------------------------------------------------- subscriptions

def test_unsubscribe_and_control_messages(client, db, organization, key):
    d = make_drone(db, organization, "U1")
    with client.websocket_connect(URL, headers=key[1]) as ws:
        opened(ws)
        a, b = subscribe(ws, channels=["telemetry"]), subscribe(ws, channels=["telemetry"], drone_id=str(d.id))
        push(client, organization, update(d))
        assert sorted(recv(ws, "telemetry")["subscriptions"]) == sorted([a["subscription_id"], b["subscription_id"]])  # one message, both named
        ws.send_json({"action": "unsubscribe", "id": 7, "subscription_id": a["subscription_id"]})
        assert recv(ws, "unsubscribed")["id"] == 7
        push(client, organization, update(d))
        assert recv(ws, "telemetry")["subscriptions"] == [b["subscription_id"]]
        ws.send_json({"action": "unsubscribe", "subscription_id": b["subscription_id"]})
        recv(ws, "unsubscribed")
        push(client, organization, update(d))
        ws.send_json({"action": "ping", "id": "p"})
        assert recv(ws)["type"] == "pong"  # no telemetry in between


def test_bad_messages_do_not_close_the_stream(client, key, monkeypatch):
    with client.websocket_connect(URL, headers=key[1]) as ws:
        opened(ws)

        def code(text=None, **body):
            ws.send_text(text) if text is not None else ws.send_json(body)
            return recv(ws, "error")["code"]
        sub = {"action": "subscribe"}
        assert code("{nope") == code("[1]") == "INVALID_MESSAGE"
        assert code(action="fly") == "UNKNOWN_ACTION"
        assert code(**sub) == code(**sub, channels=[]) == code(**sub, channels=["video"]) == code(**sub, channels="telemetry") == "INVALID_CHANNELS"
        assert code(**sub, channels=["events"], events=["mission.exploded"]) == "INVALID_EVENTS"
        assert code(**sub, channels=["events"], mission_id="x") == "INVALID_SCOPE"
        assert code(**sub, channels=["events"], mission_id=str(uuid.uuid4()), drone_id=str(uuid.uuid4())) == "INVALID_SCOPE"
        assert code(action="unsubscribe", subscription_id="zz") == "NOT_FOUND"
        assert code("x" * 9000) == "TOO_LARGE"
        monkeypatch.setattr(get_settings(), "STREAM_MAX_SUBSCRIPTIONS", 1)
        subscribe(ws)
        assert code(**sub, channels=["events"]) == "TOO_MANY_SUBSCRIPTIONS"


def test_other_organizations_cannot_be_subscribed_or_overheard(client, db, organization, key):
    org2, stranger = other_org_admin(db)
    mine, theirs = make_drone(db, organization, "MINE"), make_drone(db, org2, "THEIRS")
    m = Mission(organization_id=org2.id, name="theirs", mission_type="SAR")
    db.add(m)
    db.commit()
    with client.websocket_connect(URL, headers=key[1]) as ws:
        opened(ws)
        for scope in ({"fleet_id": str(org2.id)}, {"drone_id": str(theirs.id)}, {"mission_id": str(m.id)}):
            ws.send_json({"action": "subscribe", "channels": ["telemetry"], **scope})
            assert recv(ws, "error")["code"] == "NOT_FOUND"
        subscribe(ws)
        push(client, org2, update(theirs))
        client.portal.call(hub.publish_event, str(org2.id), {"event": "drone.alert", "mission_id": None, "drone_id": None})
        push(client, organization, update(mine))
        assert recv(ws)["drone_id"] == str(mine.id)


# ----------------------------------------------- heartbeat, disconnection

def test_server_ping_and_idle_timeout(client, key, monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "STREAM_PING_INTERVAL_S", 0.2)
    monkeypatch.setattr(s, "STREAM_IDLE_TIMEOUT_S", 1.0)
    with client.websocket_connect(URL, headers=key[1]) as alive:
        opened(alive)
        t0 = time.monotonic()
        while time.monotonic() - t0 < 1.6:  # longer than the timeout: answering pings keeps it open
            assert recv(alive, "ping", skip=())["type"] == "ping"
            alive.send_json({"action": "pong"})
        t0 = time.monotonic()
        assert closed_with(alive) == 4408 and 0.5 < time.monotonic() - t0 < 4  # and silence closes it
    assert hub.all() == []


def test_disconnect_cleans_up_and_reconnect_works(client, db, organization, key):
    d = make_drone(db, organization, "R1")
    for _ in range(3):
        with client.websocket_connect(URL, headers=key[1]) as ws:
            opened(ws)
            subscribe(ws, channels=["telemetry"])
            assert len(hub.all()) == 1
            push(client, organization, update(d))
            recv(ws, "telemetry")
        for _ in range(50):
            if not hub.all():
                break
            time.sleep(0.02)
        assert hub.all() == [] and str(organization.id) not in hub.clients
        push(client, organization, update(d))  # publishing to nobody is harmless


def test_revoking_closes_open_streams(client, db, admin_user, key):
    k, h = key
    other, h2 = make_key(db, admin_user)
    admin = auth_headers(client, admin_user.email)
    with client.websocket_connect(URL, headers=h) as a, client.websocket_connect(URL, headers=h2) as b:
        opened(a), opened(b)
        assert client.delete(f"{V1}/api-keys/{k.id}", headers=admin).status_code == 200
        assert closed_with(a) == 4401
        b.send_json({"action": "ping"})
        assert recv(b)["type"] == "pong"  # the other key is not affected
        notifications.dispatcher.revoke_user(str(admin_user.id))  # what deactivating a user does
        assert closed_with(b) == 4401


def test_key_that_expires_while_connected(client, db, key):
    k, h = key
    k.expires_at = datetime.now(timezone.utc) + timedelta(seconds=1.5)
    db.commit()
    with client.websocket_connect(URL, headers=h) as ws:
        opened(ws)
        assert closed_with(ws) == 4401


def test_slow_client_loses_old_telemetry_but_no_events(client, monkeypatch):
    """The queue of a client that does not read: telemetry is replaced, events are kept, and too many events end the stream."""
    import asyncio
    from app.websocket.public_stream import Client, Identity, StreamHub, Subscription
    monkeypatch.setattr(get_settings(), "STREAM_QUEUE_MAX", 5)

    class Ws:
        code = None

        async def close(self, code, reason):
            self.code = code

    async def go():
        h = StreamHub()
        c = Client(Ws(), Identity("o", "u", "OBSERVER"))
        h.clients["o"].add(c)  # no writer: nothing is ever sent
        c.subs["s"] = Subscription("s", frozenset(("telemetry", "events")), "fleet", "o")
        h._publish("o", "events", {"event": "mission.started"})
        for i in range(20):
            h._publish("o", "telemetry", {"n": i})
        assert len(c.queue) == 5 and c.dropped == 16 and c.queue[0][0] == "events" and '"n": 19' in c.queue[-1][1]
        for _ in range(5):
            h._publish("o", "events", {"event": "mission.started"})
        await asyncio.sleep(0.05)
        assert c.ws.code == 4413 and h.all() == []
    asyncio.run(go())


def test_event_names_are_documented():
    from pathlib import Path
    doc = (Path(__file__).resolve().parents[2] / "docs-site" / "docs" / "developer" / "websocket.md").read_text(encoding="utf-8")
    assert [n for n in EVENT_NAMES if f"`{n}`" not in doc] == []
    assert FlightEvent.__tablename__ == "flight_events"
