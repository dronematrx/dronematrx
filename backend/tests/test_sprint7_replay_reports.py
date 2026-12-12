"""Sprint 7: replay dataset, time alignment, mission reports, signed links."""
from __future__ import annotations

import csv
import io
import json
import time
import uuid

import pytest

from app.models import AuditLog, Organization
from app.models.sprint7_8 import MissionReport
from app.services import storage as storage_pkg
from app.services.replay import sync, timeline
from app.services.reports import jobs as reportjobs
from app.services.reports import schema as reportschema
from app.services.storage import signing
from app.services.storage.local_store import LocalStorage
from tests.conftest import _make_user, auth_headers
from tests.s78_support import seed_mission, session_factory_for


@pytest.fixture()
def local_store(tmp_path, monkeypatch):
    store = LocalStorage(tmp_path / "objects")
    monkeypatch.setattr(storage_pkg, "get_storage", lambda: store)
    monkeypatch.setattr("app.services.reports.jobs.get_storage", lambda: store)
    monkeypatch.setattr("app.api.routes.replay.get_storage", lambda: store)
    return store


@pytest.fixture()
def sync_reports(db, monkeypatch):
    """Run report jobs inline, inside the test transaction."""
    monkeypatch.setattr(reportjobs, "start", lambda _sf, rid: reportjobs.generate(session_factory_for(db), rid, list_segments=lambda v: []))


# ------------------------------------------------------------------ sync


def test_interpolation_is_linear_and_holds_across_gaps():
    tr = [sync.Sample(0, 0.0, 0.0, 10, 350), sync.Sample(1, 1.0, 2.0, 20, 10), sync.Sample(10, 5.0, 5.0, 30, 10)]
    p = sync.interpolate(tr, 0.5)
    assert (p.lat, p.lon, p.alt) == (0.5, 1.0, 15) and not p.stale
    assert abs(p.heading - 0.0) < 1e-9  # 350 -> 10 goes the short way through 0
    g = sync.interpolate(tr, 5.0)  # inside a 9 s gap: hold the last sample, flag stale
    assert g.stale and (g.lat, g.lon) == (1.0, 2.0) and g.age_s == 4.0
    assert sync.interpolate(tr, -0.1) is None and sync.interpolate(tr, 10.1) is None
    assert sync.gaps([0, 1, 2, 9, 10]) == [(2, 9)]


def test_video_alignment_uses_segment_clock_not_frame_index():
    t0 = 1_000_000.0
    segs = [sync.segment_from_relay(t0 + 2.0, 30.0, t0, relay_offset_s=0.25), sync.segment_from_relay(t0 + 40.0, 30.0, t0)]
    assert segs[0].start_t == pytest.approx(1.75)
    assert sync.video_position(segs, 10.0) == (0, pytest.approx(8.25))
    assert sync.video_position(segs, 35.0) is None  # between segments: missing video
    i, vt = sync.video_position(segs, 45.5)
    assert i == 1 and sync.sync_error_s(45.5, vt, segs[1]) == pytest.approx(0.0)


# ------------------------------------------------------------------ replay API


def test_replay_dataset_merges_all_sources(client, db, organization, admin_user):
    m, drones = seed_mission(db, organization)
    r = client.get(f"/missions/{m.id}/replay?video=false", headers=auth_headers(client, admin_user.email))
    assert r.status_code == 200, r.text
    ds = r.json()
    assert ds["time"]["duration_s"] == 120 and ds["mission"]["data_source"] == "simulation"
    assert {d["id"] for d in ds["drones"]} == {str(d.id) for d in drones}
    first = ds["tracks"][str(drones[0].id)]
    assert len(first) == 121 - 9  # the seeded gap (41..49) is not filled in
    kinds = {e["kind"] for e in ds["events"]}
    assert {"mission_state", "geofence_breach", "takeoff", "landing", "telemetry_gap", "battery_low"} <= kinds
    assert all(e["t"] <= n["t"] for e, n in zip(ds["events"], ds["events"][1:]))  # sorted on one time axis
    gap = next(e for e in ds["events"] if e["kind"] == "telemetry_gap")
    assert gap["t"] == 40 and gap["details"]["until_t"] == 50 and gap["derived"]
    assert [d["t"] for d in ds["detections"]] == [20, 30, 40]


def test_replay_is_organization_scoped(client, db, organization, admin_user):
    m, _ = seed_mission(db, organization)
    other = Organization(name="Other", slug=f"other-{uuid.uuid4().hex[:6]}")
    db.add(other)
    db.commit()
    intruder = _make_user(db, other, "ADMIN")
    r = client.get(f"/missions/{m.id}/replay", headers=auth_headers(client, intruder.email))
    assert r.status_code == 404  # not 403: does not reveal that the mission exists


def test_replay_without_recorded_window(client, db, organization, admin_user):
    from app.models import Mission

    m = Mission(organization_id=organization.id, name="never flown", status="draft")
    db.add(m)
    db.commit()
    r = client.get(f"/missions/{m.id}/replay", headers=auth_headers(client, admin_user.email))
    assert r.status_code == 409 and r.json()["code"] == "NO_RECORDED_DATA"


def test_replay_video_relay_down_still_returns_data(db, organization):
    from app.models import VideoSource

    m, drones = seed_mission(db, organization, n_drones=1)
    db.add(VideoSource(organization_id=organization.id, drone_id=drones[0].id, kind="sitl_camera", label="cam", path=f"p{uuid.uuid4().hex[:6]}/hi"))
    db.commit()

    def boom(_v):
        raise ConnectionError("relay down")

    ds = timeline.build(db, organization.id, m.id, list_segments=boom)
    assert ds["video"][0]["segments"] == [] and "relay down" in ds["video"][0]["error"]
    ok = timeline.build(db, organization.id, m.id, list_segments=lambda v: [{"start": "2026-12-01T10:00:30Z", "duration": 60.0},
                                                                             {"start": "2026-12-01T12:00:00Z", "duration": 5}])
    assert ok["video"][0]["segments"] == [{"start": "2026-12-01T10:00:30+00:00", "start_t": 30.0, "duration_s": 60.0}]


# ------------------------------------------------------------------ reports


def test_report_generates_pdf_json_csv(client, db, organization, operator_user, local_store, sync_reports):
    m, drones = seed_mission(db, organization)
    h = auth_headers(client, operator_user.email)
    t = time.perf_counter()
    r = client.post(f"/missions/{m.id}/reports", json={}, headers=h)
    assert r.status_code == 202, r.text
    rep = client.get(f"/missions/reports/{r.json()['id']}", headers=h).json()
    assert rep["status"] == "completed", rep
    assert time.perf_counter() - t < 90
    assert set(rep["artifacts"]) == {"mission_report.pdf", "mission_report.json", "mission_report.schema.json", "telemetry.csv",
                                     "detections.csv", "events.csv", "drones.csv"}
    row = db.get(MissionReport, uuid.UUID(rep["id"]))
    pdf = b"".join(local_store.stream(row.artifacts["mission_report.pdf"]["key"]))
    assert pdf.startswith(b"%PDF") and len(pdf) > 5000
    doc = json.loads(b"".join(local_store.stream(row.artifacts["mission_report.json"]["key"])))
    reportschema.validate(doc)  # schema validation passes
    assert doc["summary"]["data_source"] == "simulation" and doc["summary"]["drone_count"] == 2
    assert doc["coverage"]["covered_area_m2"] > 0 and 0 < doc["coverage"]["coverage_pct"] <= 100
    st = {d["name"]: d for d in doc["drones"]}
    assert st["SIM-01"]["telemetry_gaps"] == 1 and st["SIM-01"]["distance_m"] > 0
    assert len(doc["detections"]) == 3 and any(i["kind"] == "geofence_breach" for i in doc["incidents"])
    assert "battery: no recovery or charging events recorded" in doc["missing"]  # absent data is stated, not invented
    tel = list(csv.reader(io.StringIO(b"".join(local_store.stream(row.artifacts["telemetry.csv"]["key"])).decode())))
    assert tel[0][:3] == ["drone_id", "t_s", "latitude"] and len(tel) == 1 + 112 + 121
    assert all(len(r_) == len(tel[0]) for r_ in tel)


def test_report_sections_are_configurable_and_validated(client, db, organization, operator_user, local_store, sync_reports):
    m, _ = seed_mission(db, organization, n_drones=1)
    h = auth_headers(client, operator_user.email)
    assert client.post(f"/missions/{m.id}/reports", json={"sections": ["summary", "bogus"]}, headers=h).status_code == 422
    rep = client.post(f"/missions/{m.id}/reports", json={"sections": ["summary", "detections"]}, headers=h).json()
    row = db.get(MissionReport, uuid.UUID(rep["id"]))
    doc = json.loads(b"".join(local_store.stream(row.artifacts["mission_report.json"]["key"])))
    assert doc["sections"] == ["summary", "detections"] and doc["coverage"] is None and doc["drones"] == []


def test_report_failure_is_reported_not_hung(client, db, organization, operator_user, local_store, sync_reports):
    from app.models import Mission

    m = Mission(organization_id=organization.id, name="empty", status="draft")
    db.add(m)
    db.commit()
    rep = client.post(f"/missions/{m.id}/reports", json={}, headers=auth_headers(client, operator_user.email)).json()
    assert rep["status"] in ("queued", "failed")  # inline runner in tests: may already be final
    rep = client.get(f"/missions/reports/{rep['id']}", headers=auth_headers(client, operator_user.email)).json()
    assert rep["status"] == "failed" and "recorded time window" in rep["error"]


def test_observer_cannot_generate_reports(client, db, organization, observer_user):
    m, _ = seed_mission(db, organization, n_drones=1)
    assert client.post(f"/missions/{m.id}/reports", json={}, headers=auth_headers(client, observer_user.email)).status_code == 403


def test_json_schema_document():
    s = reportschema.json_schema()
    assert s["$schema"].endswith("2020-12/schema") and "summary" in s["properties"]
    with pytest.raises(Exception):
        reportschema.validate({"schema_version": "1.0"})


# ------------------------------------------------------------------ signed links


def test_signed_link_roundtrip_expiry_and_tamper():
    tok, exp = signing.sign("report", "r1", "a.pdf", "o1", "u1", ttl_s=60, now=1000)
    assert exp == 1060 and signing.verify(tok, now=1059).artifact == "a.pdf"
    with pytest.raises(signing.LinkError) as e:
        signing.verify(tok, now=1060)
    assert e.value.reason == "expired"
    body, sig = tok.split(".")
    with pytest.raises(signing.LinkError) as e:
        signing.verify(body[:-2] + "AA." + sig, now=1000)
    assert e.value.reason in ("bad_signature", "malformed")
    assert signing.sign("report", "r", "a", "o", "u")[1] - int(time.time()) == 7 * 24 * 3600


def _completed_report(client, db, organization, user, local_store):
    m, _ = seed_mission(db, organization, n_drones=1)
    h = auth_headers(client, user.email)
    rep = client.post(f"/missions/{m.id}/reports", json={}, headers=h).json()
    return rep, h


def test_download_via_signed_link_is_audited(client, db, organization, operator_user, local_store, sync_reports):
    rep, h = _completed_report(client, db, organization, operator_user, local_store)
    link = client.post(f"/missions/reports/{rep['id']}/links", json={"artifact": "mission_report.pdf"}, headers=h).json()
    assert link["url"].startswith("http") and "/files/" in link["url"]
    assert "9000" not in link["url"] and "minio" not in link["url"].lower()  # storage endpoint never exposed
    path = "/files/" + link["url"].split("/files/")[1]
    r = client.get(path)  # bearer link: no session needed
    assert r.status_code == 200 and r.content.startswith(b"%PDF")
    assert r.headers["content-disposition"].startswith("attachment")
    acts = [a.action for a in db.query(AuditLog).filter(AuditLog.resource_id == rep["id"]).all()]
    assert "file_link_issued" in acts and "file_accessed" in acts


def test_expired_link_returns_403_and_is_logged(client, db, organization, operator_user, local_store, sync_reports):
    rep, _ = _completed_report(client, db, organization, operator_user, local_store)
    tok, _ = signing.sign("report", rep["id"], "mission_report.pdf", str(organization.id), str(operator_user.id), ttl_s=-1)
    r = client.get(f"/files/{tok}")
    assert r.status_code == 403 and r.json()["code"] == "LINK_EXPIRED"
    denied = db.query(AuditLog).filter(AuditLog.action == "file_access_denied", AuditLog.resource_id == rep["id"]).all()
    assert denied and denied[-1].event_metadata["reason"] == "expired"
    assert client.get("/files/not-a-token").status_code == 403


def test_link_for_other_org_and_cross_org_token(client, db, organization, operator_user, local_store, sync_reports):
    rep, _ = _completed_report(client, db, organization, operator_user, local_store)
    other = Organization(name="Other", slug=f"other-{uuid.uuid4().hex[:6]}")
    db.add(other)
    db.commit()
    intruder = _make_user(db, other, "ADMIN")
    hi = auth_headers(client, intruder.email)
    assert client.post(f"/missions/reports/{rep['id']}/links", json={"artifact": "mission_report.pdf"}, headers=hi).status_code == 404
    assert client.get(f"/missions/reports/{rep['id']}", headers=hi).status_code == 404
    # a validly signed token that names the wrong organization is refused
    tok, _ = signing.sign("report", rep["id"], "mission_report.pdf", str(other.id), str(intruder.id))
    assert client.get(f"/files/{tok}").status_code == 404


def test_pdf_does_not_interpret_markup_in_user_text(client, db, organization, operator_user, local_store, sync_reports, tmp_path):
    """ReportLab paragraphs understand <img src=...>: unescaped, a mission name could embed a server file."""
    secret = tmp_path / "secret.png"
    secret.write_bytes(b"\x89PNG\r\n\x1a\n" + b"SECRET" * 100)
    m, _ = seed_mission(db, organization, n_drones=1, name=f'<img src="{secret.as_posix()}" width="40" height="40"/><b>pwn</b>')
    h = auth_headers(client, operator_user.email)
    rep = client.post(f"/missions/{m.id}/reports", json={}, headers=h).json()
    rep = client.get(f"/missions/reports/{rep['id']}", headers=h).json()
    assert rep["status"] == "completed", rep
    row = db.get(MissionReport, uuid.UUID(rep["id"]))
    pdf = b"".join(local_store.stream(row.artifacts["mission_report.pdf"]["key"]))
    assert b"SECRET" not in pdf and b"/Subtype /Image" not in pdf


def test_csv_cells_cannot_become_formulas():
    from app.services.reports.csv_export import _safe

    assert [_safe(x) for x in ("=HYPERLINK(1)", "+1", "-1", "@SUM(A1)", "\tx", "ok", 5)] == ["'=HYPERLINK(1)", "'+1", "'-1", "'@SUM(A1)", "'\tx", "ok", 5]
