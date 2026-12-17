"""Sprint 11: public REST endpoints, error format, OpenAPI document."""
from __future__ import annotations

import io
import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.api.v1.errors import scrub
from app.api.v1.openapi30 import leftovers
from app.main import app, public_api
from app.models import AuditLog, Detection, Drone, Mission
from app.models.simulation import SimulationSession
from app.models.sprint7_8 import FlightEvent
from app.services.simulation import orchestrator as orch_mod
from app.services.simulation.orchestrator import SimulationOrchestrator
from app.services.storage.local_store import LocalStorage
from app.services.reports import jobs as reportjobs
from tests.s11_support import V1, FakeOrchestrator, make_key
from tests.s78_support import T0, make_drone, seed_mission, session_factory_for
from tests.sim_support import SIM_AOI, FakeSimhost

MISSION = {"id", "fleet_id", "name", "mission_type", "execution_mode", "template", "status", "created_at", "updated_at", "started_at", "ended_at"}


@pytest.fixture()
def db(engine):
    """Like the shared fixture, but a rollback inside a request undoes only that request."""
    connection = engine.connect()
    trans = connection.begin()
    session = sessionmaker(bind=connection, future=True, join_transaction_mode="create_savepoint")()
    yield session
    session.close()
    trans.rollback()
    connection.close()


@pytest.fixture()
def h(db, admin_user):
    return make_key(db, admin_user, "OPERATOR")[1]


@pytest.fixture()
def sim(db, admin_user, monkeypatch, tmp_path, client):
    fake = FakeSimhost()
    monkeypatch.setattr(orch_mod, "SimhostClient", lambda *a, **k: fake)
    monkeypatch.setattr(orch_mod.settings, "SIM_WORKSPACE_DIR", str(tmp_path / "ws"))
    monkeypatch.setattr(orch_mod.settings, "SIM_DEM_SOURCE", "flat")  # no terrain download
    o = FakeOrchestrator(db, admin_user)
    monkeypatch.setattr(SimulationOrchestrator, "instance", o)
    return o


def err(r, status, code):
    assert r.status_code == status, r.text
    e = r.json()["error"]
    assert e["code"] == code, e
    return e


def create(client, h, **body):
    r = client.post(f"{V1}/missions", headers=h, json={"name": "API mission", **body})
    assert r.status_code == 201, r.text
    return r.json()["data"]


# --------------------------------------------------------------- missions

def test_create_get_update(client, h, db):
    r = client.post(f"{V1}/missions", headers=h, json={"name": "Field", "template": "survey", "area": SIM_AOI, "flight": {"altitude_m": 55}})
    assert r.status_code == 201, r.text
    d = r.json()["data"]
    assert r.headers["Location"] == f"{V1}/missions/{d['id']}"
    assert MISSION < set(d) and d["status"] in ("draft", "planning") and d["template"] == "survey"
    assert d["configuration"]["flight"]["altitude_m"] == 55 and d["area_sq_m"] > 1000 and d["missing_steps"] == ["drones", "constraints"]
    assert d["created_at"].endswith("Z")
    speed = d["configuration"]["flight"]["speed_mps"]
    r = client.patch(f"{V1}/missions/{d['id']}", headers=h, json={"name": "Field 2", "flight": {"altitude_m": 45}})
    u = r.json()["data"]
    assert r.status_code == 200 and u["name"] == "Field 2" and u["configuration"]["flight"]["altitude_m"] == 45
    assert u["configuration"]["flight"]["speed_mps"] == speed  # a field that was not sent keeps its value
    assert client.get(f"{V1}/missions/{d['id']}", headers=h).json()["data"] == u


def test_failed_create_leaves_nothing_behind(client, h, db):
    bad = {"type": "Polygon", "coordinates": [[[72.64, 23.21], [72.641, 23.211], [72.641, 23.21], [72.64, 23.211], [72.64, 23.21]]]}  # self-crossing
    r = client.post(f"{V1}/missions", headers=h, json={"name": "Broken", "template": "survey", "area": bad})
    assert r.status_code == 422, r.text
    assert client.get(f"{V1}/missions", headers=h).json()["pagination"]["total"] == 0


@pytest.mark.parametrize("body", [{}, {"name": ""}, {"name": "x", "altitud": 5}, {"name": "x", "flight": {"altitude_m": -5}}, {"name": "x", "execution_mode": "real"},
                                  {"name": "x", "drones": {}}, {"name": "x", "drones": {"simulated_count": 99}}])
def test_invalid_missions(client, h, body):
    err(client.post(f"{V1}/missions", headers=h, json=body), 422, "VALIDATION_ERROR")


def test_list_filter_sort_paginate(client, h, db, organization):
    for i in range(7):
        db.add(Mission(organization_id=organization.id, name=f"M{i}", mission_type="SAR" if i % 2 else "SURVEY", status="completed" if i < 3 else "draft",
                       execution_mode="simulation" if i == 6 else "live", created_at=datetime(2026, 1, 1 + i)))
    db.commit()

    def names(q=""):
        r = client.get(f"{V1}/missions?{q}", headers=h)
        assert r.status_code == 200, r.text
        return [m["name"] for m in r.json()["data"]]
    assert names() == ["M6", "M5", "M4", "M3", "M2", "M1", "M0"]
    assert names("sort=name&page_size=3&page=2") == ["M3", "M4", "M5"]
    assert client.get(f"{V1}/missions?page_size=3", headers=h).json()["pagination"] == {"page": 1, "page_size": 3, "total": 7, "total_pages": 3}
    assert names("page=99") == []
    assert names("status=completed&sort=name") == ["M0", "M1", "M2"]
    assert len(names("status=completed&status=draft")) == 7
    assert names("mission_type=SAR&sort=-name") == ["M5", "M3", "M1"]
    assert names("execution_mode=simulation") == ["M6"]
    assert names("created_after=2026-01-03T00:00:00Z&created_before=2026-01-05T00:00:00Z&sort=created_at") == ["M2", "M3"]
    assert names("created_after=2026-01-03T05:30:00%2B05:30&created_before=2026-01-04T00:00:00Z") == ["M2"]  # offsets are honoured
    assert names("q=m3") == ["M3"] and names("q=%25") == []  # % is text, not a wildcard
    for bad in ("sort=password", "page=0", "page_size=101", "status=flying", "created_after=yesterday",
                "created_after=2026-02-01T00:00:00Z&created_before=2026-01-01T00:00:00Z"):
        err(client.get(f"{V1}/missions?{bad}", headers=h), 422, "VALIDATION_ERROR")


def test_simulation_lifecycle(client, h, db, sim):
    m = create(client, h, execution_mode="simulation", template="survey", area=SIM_AOI, flight={"altitude_m": 40, "speed_mps": 8},
               drones={"simulated_count": 3}, constraints={"accept_unassigned": True})
    base = f"{V1}/missions/{m['id']}"
    assert m["missing_steps"] == [] and len(m["configuration"]["sensors"]["drone_ids"]) == 3
    err(client.post(f"{base}/start", headers=h), 409, "MISSION_NOT_READY")
    err(client.post(f"{base}/pause", headers=h), 409, "INVALID_STATE")
    p = client.post(f"{base}/plan", headers=h)
    assert p.status_code == 200, p.text
    plan = p.json()["data"]
    assert plan["ready"] is True, plan["checks"]
    assert plan["task_count"] > 0 and len(plan["assignments"]) == 3 and sum(a["task_count"] for a in plan["assignments"]) == plan["assigned_count"]

    sess = None

    def online():  # telemetry of the fleet, as preflight requires
        for did in m["configuration"]["sensors"]["drone_ids"]:
            d = db.get(Drone, uuid.UUID(did))
            d.status, d.gps_status, d.last_telemetry_at = "online", "3D_FIX", datetime.now(timezone.utc)
        db.commit()
    online()
    r = client.post(f"{base}/start", headers=h, json={})
    assert r.status_code == 202, r.text
    d = r.json()["data"]
    assert (d["status"], d["execution_state"]) == ("active", "running") and d["simulation_id"]
    sess = db.get(SimulationSession, uuid.UUID(d["simulation_id"]))
    assert sess is not None
    err(client.post(f"{base}/start", headers=h), 409, "INVALID_TRANSITION")
    err(client.patch(base, headers=h, json={"name": "no"}), 409, "MISSION_LOCKED")
    r = client.post(f"{base}/pause", headers=h)
    assert r.status_code == 200 and r.json()["data"]["execution_state"] == "paused" and r.json()["data"]["status"] == "active"
    err(client.post(f"{base}/pause", headers=h), 409, "INVALID_STATE")
    assert client.post(f"{base}/resume", headers=h).json()["data"]["execution_state"] == "running"
    st = client.get(f"{base}/status", headers=h).json()["data"]
    assert st["status"] == "active" and len(st["drones"]) == 3 and st["tasks_total"] == plan["assigned_count"] and st["started_at"]
    r = client.post(f"{base}/cancel", headers=h, json={"reason": "weather"})
    assert r.status_code == 200, r.text
    assert (r.json()["data"]["status"], r.json()["data"]["execution_state"]) == ("aborted", "finished")
    err(client.post(f"{base}/cancel", headers=h), 409, "INVALID_TRANSITION")
    assert sim.calls == ["launch", "pause", "resume", "finish:aborted"]
    names = [e["event"] for e in client.get(f"{base}/events", headers=h).json()["data"]]
    assert names[0] == "mission.created" and "mission.started" in names and names[-1] in ("mission.cancelled", "mission.failed")
    actions = {a.action for a in db.execute(select(AuditLog).where(AuditLog.resource_id == m["id"])).scalars()}
    assert {"mission_created", "mission_started", "mission_paused", "mission_resumed", "mission_cancelled"} <= actions


def test_plan_names_what_is_missing(client, h):
    m = create(client, h)
    e = err(client.post(f"{V1}/missions/{m['id']}/plan", headers=h), 422, "MISSION_INCOMPLETE")
    assert e["details"]["missing_steps"] == ["template", "area", "drones"]


def test_real_aircraft_are_never_commanded(client, h, db, organization):
    real = make_drone(db, organization, "HW-01", simulated=False, hardware=True)
    m = Mission(organization_id=organization.id, name="Real", mission_type="SURVEY", status="armed", execution_mode="live",
                validation_report={"passed": True}, config={"sensors": {"drone_ids": [str(real.id)]}})
    db.add(m)
    db.commit()
    for state, actions in (("armed", ["start"]), ("active", ["pause", "resume", "cancel"])):
        m.status = state
        db.commit()
        for a in actions:
            e = err(client.post(f"{V1}/missions/{m.id}/{a}", headers=h), 409, "HUMAN_APPROVAL_REQUIRED")
            assert e["details"] == {"drones": ["HW-01"]}
        db.refresh(m)
        assert m.status == state


def test_events_catch_up(client, h, db, organization):
    m, drones = seed_mission(db, organization, n_drones=2, duration_s=90, with_detections=2)
    r = client.get(f"{V1}/missions/{m.id}/events", headers=h).json()
    names = [e["event"] for e in r["data"]]
    assert sorted(names) == sorted(["mission.created", "mission.started", "mission.completed", "geofence.violation", "geofence.violation",
                                    "detection.created", "detection.created"])
    times = [e["occurred_at"] for e in r["data"]]
    assert times == sorted(times)
    cut = (T0 + timedelta(seconds=59)).isoformat().replace("+00:00", "Z")
    later = client.get(f"{V1}/missions/{m.id}/events", params={"after": cut}, headers=h).json()["data"]
    assert [e for e in r["data"] if e["occurred_at"] > cut] == later and 0 < len(later) < len(names)


# ------------------------------------------------------- fleet, telemetry

def test_fleet_and_drones(client, h, db, organization, sample_drone):
    flat = make_drone(db, organization, "SIM-77")
    flat.battery, flat.last_telemetry_at = 12, datetime.now(timezone.utc)
    off = make_drone(db, organization, "HW-9", simulated=False, hardware=True)
    db.commit()
    f = client.get(f"{V1}/fleet", headers=h).json()["data"]
    assert f["id"] == str(organization.id) and f["drones_total"] == 3 and f["by_kind"] == {"hardware": 1, "simulated": 1, "demo": 1}
    assert f["battery"]["minimum"] == 12 and f["battery"]["below_threshold"] == 1 and sum(f["by_connection"].values()) == 3
    hl = client.get(f"{V1}/fleet/health", headers=h).json()["data"]
    assert hl["health"] == "critical" and [(i["name"], i["code"]) for i in hl["issues"]] == [("SIM-77", "LOW_BATTERY")]
    r = client.get(f"{V1}/drones?sort=-battery", headers=h).json()
    assert r["pagination"]["total"] == 3 and r["data"][-1]["name"] == "SIM-77"
    assert [d["name"] for d in client.get(f"{V1}/drones?kind=simulated", headers=h).json()["data"]] == ["SIM-77"]
    assert [d["name"] for d in client.get(f"{V1}/drones?max_battery=20", headers=h).json()["data"]] == ["SIM-77"]
    assert [d["name"] for d in client.get(f"{V1}/drones?q=hw", headers=h).json()["data"]] == ["HW-9"]
    err(client.get(f"{V1}/drones?sort=secret", headers=h), 422, "VALIDATION_ERROR")
    d = client.get(f"{V1}/drones/{sample_drone.id}", headers=h).json()["data"]
    assert d["name"] == "DMX-001" and d["kind"] == "demo" and "endpoint" not in json.dumps(d)
    t = client.get(f"{V1}/drones/{sample_drone.id}/telemetry", headers=h).json()["data"]
    assert (round(t["latitude"], 4), round(t["longitude"], 4)) == (23.2156, 72.6369) and t["timestamp"].endswith("Z")
    err(client.get(f"{V1}/drones/{uuid.uuid4()}", headers=h), 404, "DRONE_NOT_FOUND")
    err(client.get(f"{V1}/drones/not-a-uuid", headers=h), 422, "VALIDATION_ERROR")
    assert client.get(f"{V1}/drones/{off.id}", headers=h).json()["data"]["connection_status"] in ("offline", "no_telemetry", "stale")


def test_telemetry_history(client, h, db, organization):
    _, drones = seed_mission(db, organization, n_drones=1, duration_s=100, gap=None, with_detections=0)
    q = {"start": T0.isoformat(), "end": (T0 + timedelta(seconds=100)).isoformat()}
    url = f"{V1}/drones/{drones[0].id}/telemetry/history"
    d = client.get(url, params=q, headers=h).json()["data"]
    assert d["samples"] == len(d["points"]) >= 100
    thin = client.get(url, params={**q, "max_points": 10}, headers=h).json()["data"]
    assert len(thin["points"]) == 10 and thin["samples"] == d["samples"]
    assert thin["points"][0] == d["points"][0] and thin["points"][-1] == d["points"][-1]
    err(client.get(url, params={"start": T0.isoformat(), "end": (T0 + timedelta(hours=25)).isoformat()}, headers=h), 422, "VALIDATION_ERROR")
    err(client.get(url, params={"start": q["end"], "end": q["start"]}, headers=h), 422, "VALIDATION_ERROR")


# ------------------------------------------------------------- detections

def test_detections(client, h, db, organization):
    m, drones = seed_mission(db, organization, n_drones=2, duration_s=60, with_detections=3)
    d0 = db.execute(select(Detection).order_by(Detection.inferred_at)).scalars().first()
    d0.label, d0.thumbnail, d0.thumbnail_type = "car", b"\x89PNG\r\n\x1a\nfake", "image/png"
    db.commit()

    def ids(**q):
        r = client.get(f"{V1}/detections", params=q, headers=h)
        assert r.status_code == 200, r.text
        return [x["id"] for x in r.json()["data"]]
    assert len(ids()) == 3 and ids(sort="detected_at")[0] == str(d0.id) == ids()[-1]
    assert ids(type="car") == [str(d0.id)] and len(ids(type="person")) == 2
    assert len(ids(mission_id=str(m.id))) == 3 and ids(mission_id=str(uuid.uuid4())) == []
    assert len(ids(drone_id=str(drones[0].id))) == 3 and ids(drone_id=str(drones[1].id)) == []
    assert ids(detected_before=(T0 + timedelta(seconds=25)).isoformat()) == [str(d0.id)]
    assert len(ids(min_confidence=0.75)) == 1 and len(ids(review_status="pending")) == 3
    one = client.get(f"{V1}/detections/{d0.id}", headers=h).json()["data"]
    assert one["media"] == [{"kind": "thumbnail", "path": f"/detections/{d0.id}/media"}] and one["bounding_box"]["w"] == 0.2
    img = client.get(V1 + one["media"][0]["path"], headers=h)
    assert img.status_code == 200 and img.headers["content-type"].startswith("image/") and img.content == d0.thumbnail
    other = next(i for i in ids() if i != str(d0.id))
    assert client.get(f"{V1}/detections/{other}/media", headers=h).status_code == 404
    err(client.get(f"{V1}/detections/{uuid.uuid4()}", headers=h), 404, "DETECTION_NOT_FOUND")


# ---------------------------------------------------------------- reports

def test_report_generate_follow_download(client, h, db, organization, admin_user, tmp_path, monkeypatch):
    store = LocalStorage(tmp_path / "objects")
    monkeypatch.setattr("app.services.reports.jobs.get_storage", lambda: store)
    monkeypatch.setattr("app.api.v1.reports.get_storage", lambda: store)
    started = []
    monkeypatch.setattr(reportjobs, "start", lambda _sf, rid: started.append(rid))
    m, _ = seed_mission(db, organization, n_drones=1, duration_s=60)
    r = client.post(f"{V1}/missions/{m.id}/reports", headers=h)
    assert r.status_code == 202, r.text
    rep = r.json()["data"]
    assert rep["status"] == "queued" and r.headers["Location"] == f"{V1}/reports/{rep['id']}"
    err(client.get(f"{V1}/reports/{rep['id']}/download", headers=h), 409, "REPORT_NOT_READY")
    reportjobs.generate(session_factory_for(db), started[0], list_segments=lambda v: [])
    rep = client.get(f"{V1}/reports/{rep['id']}", headers=h).json()["data"]
    assert rep["status"] == "completed" and {"mission_report.pdf", "mission_report.json"} <= {f["name"] for f in rep["files"]}
    pdf = client.get(f"{V1}/reports/{rep['id']}/download", headers=h)
    assert pdf.status_code == 200 and pdf.content[:5] == b"%PDF-" and "attachment" in pdf.headers["content-disposition"]
    js = client.get(f"{V1}/reports/{rep['id']}/download?format=json", headers=h)
    assert js.headers["content-type"].startswith("application/json") and json.load(io.BytesIO(js.content))
    csv = next(f["name"] for f in rep["files"] if f["name"].endswith(".csv"))
    assert client.get(f"{V1}/reports/{rep['id']}/download", params={"file": csv}, headers=h).status_code == 200
    err(client.get(f"{V1}/reports/{rep['id']}/download?file=../../etc/passwd", headers=h), 404, "FILE_NOT_FOUND")
    for path in (f"missions/{m.id}/reports", f"reports?mission_id={m.id}&status=completed"):
        assert [x["id"] for x in client.get(f"{V1}/{path}", headers=h).json()["data"]] == [rep["id"]]
    _, observer = make_key(db, admin_user, "OBSERVER")
    err(client.get(f"{V1}/reports/{rep['id']}/download", headers=observer), 403, "FORBIDDEN")
    err(client.post(f"{V1}/missions/{m.id}/reports", headers=observer), 403, "FORBIDDEN")


def test_report_needs_a_flown_mission(client, h):
    m = create(client, h)
    err(client.post(f"{V1}/missions/{m['id']}/reports", headers=h), 409, "NO_RECORDED_DATA")


# ----------------------------------------------------------------- errors

def test_unknown_paths_and_methods_use_the_same_format(client, h):
    err(client.get(f"{V1}/nope", headers=h), 404, "NOT_FOUND")
    err(client.put(f"{V1}/missions", headers=h, json={}), 405, "METHOD_NOT_ALLOWED")
    err(client.post(f"{V1}/missions", headers=h, content=b"{not json"), 422, "VALIDATION_ERROR")


def test_server_failures_do_not_describe_the_infrastructure(client, h, monkeypatch):
    from sqlalchemy.exc import OperationalError
    from app.api.v1 import missions as mod

    def boom(*a, **k):
        raise OperationalError("SELECT secret FROM users", {}, Exception("could not connect to 10.0.0.5:5433 password=hunter2"))
    monkeypatch.setattr(mod, "paginate", boom)
    r = client.get(f"{V1}/missions", headers=h)
    err(r, 503, "UNAVAILABLE")
    assert not any(x in r.text for x in ("SELECT", "10.0.0.5", "hunter2", "Traceback"))


@pytest.mark.parametrize("text,gone", [
    ("cannot reach http://localhost:8100/health now", "8100"), ("host 192.168.1.50:14550 refused", "192.168"),
    (r"missing D:\srv\app\x.py", "srv"), ("open /var/lib/app/data.bin failed", "/var"), ("nats://nats:4222 down", "4222")])
def test_scrub(text, gone):
    assert gone not in scrub(text) and "[redacted]" in scrub(text)


def test_scrub_keeps_normal_text():
    for t in ("Battery 20/30 % and 5 m/s", "Mission is draft; draft -> active", "SIM-01: altitude 40.5 m", "image/png"):
        assert scrub(t) == t


# ---------------------------------------------------------------- OpenAPI

def test_openapi_is_3_0_and_complete(client):
    r = client.get(f"{V1}/openapi.json")
    doc = r.json()
    assert r.status_code == 200 and doc["openapi"].startswith("3.0.") and leftovers(doc) == []
    ops = [(p, m, o) for p, x in doc["paths"].items() for m, o in x.items()]
    ids = [o["operationId"] for *_, o in ops]
    assert len(set(ids)) == len(ids) == 31
    refs = set()

    def walk(n):
        if isinstance(n, dict):
            if "$ref" in n:
                refs.add(n["$ref"].rsplit("/", 1)[1])
            for v in n.values():
                walk(v)
        elif isinstance(n, list):
            for v in n:
                walk(v)
    walk(doc)
    assert refs <= set(doc["components"]["schemas"])
    known = {t["name"] for t in doc["tags"]}
    for p, m, o in ops:
        assert o["summary"] and o["security"] == [{"ApiKey": []}, {"UserToken": []}] and set(o["tags"]) <= known, (p, m)
        for code in ("401", "422", "429"):
            assert o["responses"][code]["content"]["application/json"]["schema"]["$ref"].endswith("/ErrorOut"), (p, m, code)


def test_swagger_ui_is_served(client):
    r = client.get(f"{V1}/docs")
    assert r.status_code == 200 and "swagger-ui" in r.text and f"{V1}/openapi.json" in r.text


def test_published_document_is_current():
    """docs-site/openapi.json feeds the API reference. Refresh: python scripts/export_openapi.py"""
    f = Path(__file__).resolve().parents[2] / "docs-site" / "openapi.json"
    assert json.loads(f.read_text(encoding="utf-8")) == json.loads(json.dumps(public_api.openapi()))


def test_web_app_api_is_unchanged(client):
    """The public API is added next to the internal one; it replaces nothing."""
    assert client.get("/health").status_code == 200
    paths = app.openapi()["paths"]
    assert "/missions" in paths and not any(p.startswith("/api/v1") for p in paths)
