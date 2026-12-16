"""Sprint 9.1 analytics (values checked against the database rows they come from),
9.4 notifications (persistence, dedupe, scoping, read state, delivery after commit)
and 10.4 offline store-and-forward sync (idempotency, conflicts, re-authorisation)."""
from __future__ import annotations

import csv
import io
import math
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, text

from app.models import Detection, DroneTelemetry, FlightEvent, Mission, Organization
from app.models.sprint9_10 import Notification
from app.services import notifications as notes
from tests.conftest import _make_user, auth_headers
from tests.s78_support import T0, seed_mission

RANGE = {"start": (T0 - timedelta(days=1)).isoformat(), "end": (T0 + timedelta(days=1)).isoformat()}


def _hav(a, b):
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    x = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(b[1] - a[1]) / 2) ** 2
    return 2 * 6_371_000 * math.asin(math.sqrt(x))


def _expected_flight(db, drone_ids):
    """Independent re-computation of airborne time/distance from the raw rows."""
    air = dist = 0.0
    for did in drone_ids:
        rows = db.execute(select(DroneTelemetry).where(DroneTelemetry.drone_id == did).order_by(DroneTelemetry.timestamp)).scalars().all()
        for a, b in zip(rows, rows[1:]):
            gap = (b.timestamp - a.timestamp).total_seconds()
            if gap <= 10 and a.alt > 1 and b.alt > 1:
                air += gap
                dist += _hav((a.lat, a.lon), (b.lat, b.lon))
    return air, dist


def _other_org(db):
    o = Organization(name="Other", slug=f"o-{uuid.uuid4().hex[:6]}")
    db.add(o)
    db.commit()
    return o


# ------------------------------------------------------------------ analytics

def test_kpis_match_database_records(client, db, organization, operator_user):
    m, drones = seed_mission(db, organization, n_drones=2, duration_s=120, with_detections=4)
    dets = db.execute(select(Detection).where(Detection.mission_id == m.id)).scalars().all()
    dets[0].review_status, dets[1].review_status, dets[2].review_status = "accepted", "accepted", "rejected"
    aborted = Mission(organization_id=organization.id, name="Aborted run", mission_type="SAR", status="aborted", execution_mode="live",
                      start_time=T0, end_time=T0 + timedelta(minutes=5))
    db.add(aborted)
    db.commit()
    other = _other_org(db)
    seed_mission(db, other, n_drones=1, duration_s=30, with_detections=9, name="Not ours")

    k = client.get("/analytics/kpis", headers=auth_headers(client, operator_user.email), params=RANGE).json()
    air, dist = _expected_flight(db, [d.id for d in drones])
    assert k["total_missions"]["value"] == 2
    assert k["completed_missions"] == {"value": 1, "by_source": {"simulation": 1}}
    assert k["failed_missions"]["value"] == 1 and k["failed_missions"]["by_source"] == {"demo": 1}
    assert abs(k["flight_hours"]["value"] - air / 3600) < 1e-3 and air > 0
    assert abs(k["distance_km"]["value"] - dist / 1000) < 0.01
    assert k["detections"]["value"] == 4 and k["detections"]["by_review"] == {"pending": 1, "accepted": 2, "rejected": 1}
    acc = k["detection_accuracy"]
    assert acc["precision"] == round(2 / 3, 4) and acc["reviewed"] == 3 and acc["recall"] is None
    assert k["drones_registered"]["value"] == 2  # the other organization's drone is not counted
    assert "state of health is not reported" in k["battery_health"]["definition"]


def test_date_range_and_source_filters(client, db, organization, operator_user):
    seed_mission(db, organization, n_drones=1, duration_s=60)
    h = auth_headers(client, operator_user.email)
    later = {"start": (T0 + timedelta(days=3)).isoformat(), "end": (T0 + timedelta(days=4)).isoformat()}
    empty = client.get("/analytics/kpis", headers=h, params=later).json()
    assert empty["total_missions"]["value"] == 0 and empty["flight_hours"]["value"] == 0 and empty["detection_accuracy"]["available"] is False
    assert client.get("/analytics/kpis", headers=h, params={**RANGE, "source": "hardware"}).json()["total_missions"]["value"] == 0
    assert client.get("/analytics/kpis", headers=h, params={**RANGE, "source": "simulation"}).json()["total_missions"]["value"] == 1
    assert client.get("/analytics/kpis", headers=h, params={"start": RANGE["end"], "end": RANGE["start"]}).status_code == 422
    assert client.get("/analytics/kpis", headers=h, params={**RANGE, "bucket": "hour"}).status_code == 422


def test_coverage_battery_detections_timeline(client, db, organization, operator_user):
    m, drones = seed_mission(db, organization, n_drones=2, duration_s=120, with_detections=5)
    h = auth_headers(client, operator_user.email)
    cov = client.get("/analytics/coverage", headers=h, params={**RANGE, "bucket": "day"}).json()
    aoi = db.execute(text("SELECT ST_Area(aoi_geometry) FROM missions WHERE id = :id"), {"id": m.id}).scalar_one() / 1e6
    assert abs(cov["total_km2"] - aoi) < 1e-3
    hit = [b for b in cov["buckets"] if b["missions"]]
    assert len(hit) == 1 and hit[0]["mission_ids"] == [str(m.id)] and abs(hit[0]["cumulative_km2"] - aoi) < 1e-3

    bat = client.get("/analytics/battery", headers=h, params={**RANGE, "bucket": "day"}).json()
    assert {s["drone_id"] for s in bat["series"]} == {str(d.id) for d in drones}
    first = next(p for p in bat["drones"] if p["drone_id"] == str(drones[1].id))
    assert abs(first["used_pct"] - (95 - (95 - 120 * 0.6))) < 0.5  # seeded discharge 0.6 %/s over 120 s
    det = client.get("/analytics/detections", headers=h, params=RANGE).json()
    assert det["total"] == 5 and sum(b["count"] for b in det["confidence_histogram"]) == 5 and det["models"][0]["model"] == "onnx:yolov8n"
    tl = client.get("/analytics/timeline", headers=h, params=RANGE).json()
    bar = next(b for b in tl["bars"] if b["mission_id"] == str(m.id) and b["kind"] == "mission")
    assert bar["start"].startswith("2026-12-01T10:00") and bar["status"] == "completed" and bar["source"] == "simulation"


def test_csv_export_per_chart_and_permissions(client, db, organization, observer_user):
    seed_mission(db, organization, n_drones=1, duration_s=60, with_detections=2)
    analyst = _make_user(db, organization, "ANALYST")
    ha, ho = auth_headers(client, analyst.email), auth_headers(client, observer_user.email)
    for chart, header in (("kpis", "metric"), ("coverage", "bucket_start"), ("detections", "category"), ("battery", "bucket_start"), ("timeline", "kind")):
        r = client.get(f"/analytics/{chart}", headers=ha, params={**RANGE, "format": "csv"})
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv"), chart
        rows = list(csv.reader(io.StringIO(r.text)))
        assert rows[0] == ["# Drone MatrX analytics export"] and ["# chart", chart] in rows
        assert any(row and row[0] == header for row in rows), chart
        assert client.get(f"/analytics/{chart}", headers=ho, params={**RANGE, "format": "csv"}).status_code == 403
        assert client.get(f"/analytics/{chart}", headers=ho, params=RANGE).status_code == 200  # observers can view


def test_analytics_never_mixes_organizations(client, db, organization, operator_user):
    other = _other_org(db)
    seed_mission(db, other, n_drones=2, duration_s=60, with_detections=3, name="Foreign")
    h = auth_headers(client, operator_user.email)
    for chart in ("kpis", "coverage", "detections", "battery", "timeline"):
        body = client.get(f"/analytics/{chart}", headers=h, params=RANGE).text
        assert "Foreign" not in body
    assert client.get("/analytics/kpis", headers=h, params=RANGE).json()["detections"]["value"] == 0


# ------------------------------------------------------------------ notifications

def test_flight_events_create_one_notification_each(client, db, organization, operator_user, observer_user):
    from app.services import flight_events
    from tests.s78_support import make_drone
    d = make_drone(db, organization, "SIM-N1")
    e = flight_events.record(db, organization.id, "geofence_breach", "Entered exclusion zone School", severity="warning", drone=d)
    flight_events.record(db, organization.id, "telemetry_gap", "not notification-worthy", drone=d)
    rows = db.execute(select(Notification).where(Notification.organization_id == organization.id)).scalars().all()
    assert len(rows) == 1 and rows[0].category == "geofence" and rows[0].source == "simulation"
    # the same event cannot create a second notification
    assert notes.from_flight_event(db, e) is None
    h = auth_headers(client, observer_user.email)
    listed = client.get("/notifications", headers=h).json()
    assert listed["unread"] == 1 and listed["items"][0]["title"] == "Geofence breach" and listed["items"][0]["drone_id"] == str(d.id)


def test_notification_scoping_user_role_and_org(client, db, organization, operator_user, observer_user, admin_user):
    other = _other_org(db)
    notes.notify(db, organization.id, "security", "warning", "Admins only", dedupe_key="a", min_role="ADMIN")
    notes.notify(db, organization.id, "mission", "info", "For the operator", dedupe_key="b", user_id=operator_user.id)
    notes.notify(db, other.id, "mission", "info", "Other org", dedupe_key="c")
    notes.notify(db, organization.id, "system", "error", "Everyone", dedupe_key="d")
    db.commit()

    def titles(u):
        return {i["title"] for i in client.get("/notifications", headers=auth_headers(client, u.email)).json()["items"]}
    assert titles(admin_user) == {"Admins only", "Everyone"}
    assert titles(operator_user) == {"For the operator", "Everyone"}
    assert titles(observer_user) == {"Everyone"}
    foreign = db.execute(select(Notification).where(Notification.organization_id == other.id)).scalar_one()
    h = auth_headers(client, observer_user.email)
    assert client.post("/notifications/read", headers=h, json={"ids": [str(foreign.id)]}).json()["updated"] == 0


def test_read_state_is_per_user_and_paginated(client, db, organization, operator_user, observer_user):
    for i in range(5):
        notes.notify(db, organization.id, "mission", "info", f"N{i}", dedupe_key=f"n{i}")
    db.commit()
    ho, hb = auth_headers(client, operator_user.email), auth_headers(client, observer_user.email)
    page = client.get("/notifications", headers=ho, params={"page_size": 2}).json()
    assert page["total"] == 5 and len(page["items"]) == 2 and page["unread"] == 5
    first = page["items"][0]["id"]
    assert client.post("/notifications/read", headers=ho, json={"ids": [first]}).json()["unread"] == 4
    assert client.get("/notifications/unread-count", headers=hb).json()["unread"] == 5  # other user unaffected
    assert client.post("/notifications/archive", headers=ho, json={"ids": [first]}).json()["updated"] == 1
    assert client.get("/notifications", headers=ho).json()["total"] == 4
    assert client.get("/notifications", headers=ho, params={"include_archived": True}).json()["total"] == 5
    assert client.post("/notifications/read-all", headers=ho).json()["unread"] == 0
    assert client.get("/notifications", headers=ho, params={"unread_only": True}).json()["total"] == 0
    since = client.get("/notifications", headers=ho, params={"after": datetime.now(timezone.utc).isoformat()}).json()
    assert since["total"] == 0


def test_delivery_happens_only_after_commit(db, organization, monkeypatch):
    sent = []
    monkeypatch.setattr(notes.dispatcher, "deliver", lambda *a: sent.append(a))
    sp = db.begin_nested()
    notes.notify(db, organization.id, "mission", "info", "rolled back", dedupe_key="rb")
    sp.rollback()
    assert sent == []
    notes.notify(db, organization.id, "mission_complete", "success", "kept", dedupe_key="ok")
    assert sent == []
    db.commit()
    assert len(sent) == 1 and sent[0][0]["title"] == "kept" and sent[0][1] == str(organization.id)


def test_mission_completion_notifies(client, db, organization, operator_user):
    from app.services.mission_state_service import MissionStateService
    m = Mission(organization_id=organization.id, name="Survey north", mission_type="SAR", status="active", execution_mode="simulation", start_time=T0)
    db.add(m)
    db.commit()
    MissionStateService(db).transition(m, "completed", operator_user, run_guards=False)
    n = db.execute(select(Notification).where(Notification.mission_id == m.id)).scalar_one()
    assert n.category == "mission_complete" and n.title == "Mission completed: Survey north" and n.source == "simulation"


# ------------------------------------------------------------------ offline sync

def _op(kind, payload, cid=None, occurred=None):
    return {"client_op_id": cid or uuid.uuid4().hex, "kind": kind, "payload": payload,
            "occurred_at": (occurred or datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()}


def test_offline_sync_is_idempotent_and_notes_reach_replay_and_analytics(client, db, organization, operator_user):
    m, _ = seed_mission(db, organization, n_drones=1, duration_s=30)
    h = auth_headers(client, operator_user.email)
    op = _op("mission_note", {"mission_id": str(m.id), "text": "Wind picking up, holding at 40 m"}, occurred=T0 + timedelta(seconds=10))
    r1 = client.post("/offline/sync", headers=h, json={"ops": [op]}).json()["results"][0]
    r2 = client.post("/offline/sync", headers=h, json={"ops": [op]}).json()["results"][0]
    assert r1["status"] == "applied" and r2["replayed"] is True and r2["result"] == r1["result"]
    notes_ = db.execute(select(FlightEvent).where(FlightEvent.kind == "operator_note", FlightEvent.mission_id == m.id)).scalars().all()
    assert len(notes_) == 1 and notes_[0].occurred_at == T0 + timedelta(seconds=10) and notes_[0].source == "operator"
    replay = client.get(f"/missions/{m.id}/replay", headers=h).json()
    assert any(e.get("kind") == "operator_note" for e in replay.get("events", [])), "offline note shows on the replay timeline"


def test_offline_edit_conflicts_instead_of_overwriting(client, db, organization, operator_user):
    m = Mission(organization_id=organization.id, name="Plan A", mission_type="SAR", status="planning", execution_mode="live")
    db.add(m)
    db.commit()
    db.refresh(m)
    h = auth_headers(client, operator_user.email)
    snap = next(x for x in client.get("/offline/snapshot", headers=h).json()["missions"] if x["id"] == str(m.id))
    base = snap["updated_at"]
    db.execute(text("UPDATE missions SET name = 'Plan A (server edit)', updated_at = now() + interval '1 second' WHERE id = :id"), {"id": m.id})
    db.commit()
    stale = _op("mission_update", {"mission_id": str(m.id), "base_updated_at": base, "changes": {"name": "Plan A (offline edit)"}})
    res = client.post("/offline/sync", headers=h, json={"ops": [stale]}).json()["results"][0]
    assert res["status"] == "conflict" and res["result"]["server"]["name"] == "Plan A (server edit)"
    db.refresh(m)
    assert m.name == "Plan A (server edit)"
    fresh_base = res["result"]["server"]["updated_at"]
    ok = client.post("/offline/sync", headers=h, json={"ops": [_op("mission_update", {"mission_id": str(m.id), "base_updated_at": fresh_base,
                                                                                         "changes": {"name": "Plan A (merged)"}})]}).json()["results"][0]
    assert ok["status"] == "applied"
    db.refresh(m)
    assert m.name == "Plan A (merged)"


def test_offline_sync_reauthorises_and_isolates(client, db, organization, operator_user, observer_user):
    m, _ = seed_mission(db, organization, n_drones=1, duration_s=10)
    other = _other_org(db)
    foreign, _ = seed_mission(db, other, n_drones=1, duration_s=10, name="Foreign")
    op = _op("mission_note", {"mission_id": str(m.id), "text": "observer note"})
    assert client.post("/offline/sync", headers=auth_headers(client, observer_user.email), json={"ops": [op]}).status_code == 403
    h = auth_headers(client, operator_user.email)
    r = client.post("/offline/sync", headers=h, json={"ops": [_op("mission_note", {"mission_id": str(foreign.id), "text": "x"})]}).json()["results"][0]
    assert r["status"] == "rejected" and r["result"]["error"] == "mission not found"
    bad = client.post("/offline/sync", headers=h, json={"ops": [_op("drop_tables", {})]}).json()["results"][0]
    assert bad["status"] == "rejected"
    # a reused id from another organization is not replayed across tenants
    stranger = _make_user(db, other, "OPERATOR")
    shared = uuid.uuid4().hex
    client.post("/offline/sync", headers=auth_headers(client, stranger.email),
                json={"ops": [_op("mission_note", {"mission_id": str(foreign.id), "text": "theirs"}, cid=shared)]})
    mine = client.post("/offline/sync", headers=h, json={"ops": [_op("mission_note", {"mission_id": str(m.id), "text": "mine"}, cid=shared)]}).json()
    assert mine["results"][0]["status"] == "rejected" and "theirs" not in str(mine)


def test_csv_cells_are_formula_safe_and_empty_cells_stay_empty():
    from app.services.analytics import _csv_cell

    assert [_csv_cell(v) for v in ("=HYPERLINK(1)", "+1", "-1", "@SUM(A1)", "\tx", "\rx")] == \
        ["'=HYPERLINK(1)", "'+1", "'-1", "'@SUM(A1)", "'\tx", "'\rx"]
    assert _csv_cell("") == "" and _csv_cell(None) == "" and _csv_cell(-3.5) == -3.5 and _csv_cell("ok") == "ok"
