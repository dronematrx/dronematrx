"""Sprint 7.4: clip (MP4 + picture-in-picture) and snapshot (PNG) export.

The DVR fetch is replaced by synthetic ffmpeg test sources (testsrc), so the
real ffmpeg composite / encode / upload / cleanup path is exercised."""
from __future__ import annotations

import glob
import os
import subprocess
import tempfile
import threading
import uuid

import pytest

from app.models import AuditLog, VideoSource
from app.models.sprint7_8 import MediaExport
from app.services.exports import ffmpeg
from app.services.exports import jobs as exportjobs
from app.services.mission_control.video import VideoError
from app.services.storage.local_store import LocalStorage
from tests.conftest import auth_headers
from tests.s78_support import seed_mission, session_factory_for


def synth(path: str, start: str, duration_s: float, dest, size="640x360", src="testsrc2") -> int:
    subprocess.run([ffmpeg.ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"{src}=size={size}:rate=15",
                    "-t", f"{duration_s}", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(dest)], check=True)
    return os.path.getsize(dest)


def probe_duration(data: bytes) -> float:
    with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as f:
        f.write(data)
    try:
        out = subprocess.run([ffmpeg.ffmpeg_exe(), "-hide_banner", "-i", f.name], capture_output=True, text=True).stderr
    finally:
        os.unlink(f.name)
    hh, mm, ss = out.split("Duration: ")[1].split(",")[0].split(":")
    return int(hh) * 3600 + int(mm) * 60 + float(ss)


@pytest.fixture()
def store(tmp_path, monkeypatch):
    s = LocalStorage(tmp_path / "objects")
    monkeypatch.setattr("app.services.exports.jobs.get_storage", lambda: s)
    monkeypatch.setattr("app.api.routes.replay.get_storage", lambda: s)
    return s


@pytest.fixture()
def inline(db, monkeypatch):
    calls = {"fetch": synth}
    monkeypatch.setattr(exportjobs, "start", lambda _sf, eid: exportjobs.generate(session_factory_for(db), eid, fetch=lambda *a: calls["fetch"](*a)))
    return calls


@pytest.fixture()
def mission(db, organization):
    m, drones = seed_mission(db, organization, n_drones=2, gap=None, with_detections=0)
    feeds = []
    for d in drones:
        v = VideoSource(organization_id=organization.id, drone_id=d.id, kind="sitl_camera", label=f"{d.name} cam", path=f"t{uuid.uuid4().hex[:8]}/hi")
        db.add(v)
        feeds.append(v)
    db.commit()
    return m, feeds


def test_clip_with_pip_is_exported_and_downloadable(client, db, organization, operator_user, store, inline, mission):
    m, (main, pip) = mission
    h = auth_headers(client, operator_user.email)
    before = set(glob.glob(os.path.join(tempfile.gettempdir(), "dmx-export-*")))
    r = client.post(f"/missions/{m.id}/exports", json={"kind": "clip", "t": 10, "duration_s": 8, "feed_id": str(main.id),
                                                      "pip_feed_id": str(pip.id), "pip_position": "bottom-left"}, headers=h)
    assert r.status_code == 202, r.text
    e = client.get(f"/missions/exports/{r.json()['id']}", headers=h).json()
    assert e["status"] == "completed", e
    assert e["progress"] == 100 and e["result"]["pip"] is True and e["result"]["missing"] == []
    assert e["start_at"].startswith("2026-12-01T10:00:10") and e["filename"].endswith("_8s.mp4")
    link = client.post(f"/missions/exports/{e['id']}/link", headers=h).json()
    got = client.get("/files/" + link["url"].split("/files/")[1])
    assert got.status_code == 200 and got.headers["content-type"] == "video/mp4"
    assert abs(probe_duration(got.content) - 8.0) < 0.3
    assert set(glob.glob(os.path.join(tempfile.gettempdir(), "dmx-export-*"))) == before  # temp files cleaned up
    acts = {a.action for a in db.query(AuditLog).filter(AuditLog.resource_id == e["id"])}
    assert {"clip_export_requested", "file_link_issued", "file_accessed"} <= acts


def test_snapshot_png(client, db, organization, operator_user, store, inline, mission):
    m, (main, pip) = mission
    h = auth_headers(client, operator_user.email)
    e = client.post(f"/missions/{m.id}/exports", json={"kind": "snapshot", "t": 30, "feed_id": str(main.id), "pip_feed_id": str(pip.id)},
                    headers=h).json()
    e = client.get(f"/missions/exports/{e['id']}", headers=h).json()
    assert e["status"] == "completed" and e["filename"].endswith(".png")
    data = b"".join(store.stream(db.get(MediaExport, uuid.UUID(e["id"])).storage_key))
    assert data.startswith(b"\x89PNG\r\n\x1a\n")
    w, hgt = int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    assert (w, hgt) == (640, 360)


def test_missing_pip_feed_degrades_not_fails(client, db, organization, operator_user, store, inline, mission):
    m, (main, pip) = mission

    def fetch(path, start, dur, dest):
        if path == pip.path:
            raise VideoError("NO_RECORDING", "No recording covers that time range for this feed", 404)
        return synth(path, start, dur, dest)

    inline["fetch"] = fetch
    h = auth_headers(client, operator_user.email)
    e = client.post(f"/missions/{m.id}/exports", json={"kind": "clip", "t": 0, "duration_s": 3, "feed_id": str(main.id), "pip_feed_id": str(pip.id)},
                    headers=h).json()
    e = client.get(f"/missions/exports/{e['id']}", headers=h).json()
    assert e["status"] == "completed" and e["result"]["pip"] is False
    assert "picture-in-picture" in e["result"]["missing"][0]


def test_missing_main_recording_fails_cleanly(client, db, organization, operator_user, store, inline, mission):
    m, (main, _) = mission

    def fetch(*_a):
        raise VideoError("NO_RECORDING", "No recording covers that time range for this feed", 404)

    inline["fetch"] = fetch
    h = auth_headers(client, operator_user.email)
    e = client.post(f"/missions/{m.id}/exports", json={"kind": "clip", "t": 0, "duration_s": 3, "feed_id": str(main.id)}, headers=h).json()
    e = client.get(f"/missions/exports/{e['id']}", headers=h).json()
    assert e["status"] == "failed" and "No recording" in e["error"]
    assert client.post(f"/missions/exports/{e['id']}/link", headers=h).status_code == 409


def test_cancel_terminates_ffmpeg(db, organization, operator_user, store, mission, tmp_path, monkeypatch):
    m, (main, _) = mission
    monkeypatch.setattr(exportjobs, "_work_dir", lambda: str(tmp_path))
    e = exportjobs.request_export(db, operator_user, m.id, "clip", 0, 100, str(main.id))
    ev = threading.Event()
    calls = {"n": 0}
    orig = exportjobs.ffmpeg.run

    def run(args, duration_s=None, on_progress=None, cancel=None, **kw):
        def prog(f):
            calls["n"] += 1
            if calls["n"] == 2:
                ev.set()  # operator presses cancel mid-encode
            on_progress(f)
        return orig(args, duration_s, prog, cancel, **kw)

    exportjobs.ffmpeg.run, saved = run, orig
    try:
        exportjobs.generate(session_factory_for(db), e.id, ev, fetch=lambda p, s, d, dest: synth(p, s, d, dest, size="1280x720"))
    finally:
        exportjobs.ffmpeg.run = saved
    db.refresh(e)
    assert e.status == "cancelled" and e.storage_key is None
    # ffmpeg is reaped before cleanup, so nothing is left behind (Windows keeps files of a running process locked).
    assert list(tmp_path.glob("dmx-export-*")) == [], "cancelled export left its temp directory behind"


@pytest.mark.parametrize("body,code", [
    ({"kind": "clip", "t": 0, "duration_s": 0.0}, 422),
    ({"kind": "clip", "t": 0, "duration_s": 99999}, 422),
    ({"kind": "clip", "t": 5000, "duration_s": 5}, 422),
    ({"kind": "gif", "t": 0}, 422),
])
def test_export_validation(client, db, organization, operator_user, store, inline, mission, body, code):
    m, (main, _) = mission
    r = client.post(f"/missions/{m.id}/exports", json={**body, "feed_id": str(main.id)}, headers=auth_headers(client, operator_user.email))
    assert r.status_code == code, r.text


def test_export_rejects_foreign_feed_and_observer(client, db, organization, operator_user, observer_user, store, inline, mission):
    m, (main, _) = mission
    _, other_drones = seed_mission(db, organization, n_drones=1, gap=None, with_detections=0, name="other mission")
    v = VideoSource(organization_id=organization.id, drone_id=other_drones[0].id, kind="sitl_camera", label="x", path=f"t{uuid.uuid4().hex[:8]}/hi")
    db.add(v)
    db.commit()
    h = auth_headers(client, operator_user.email)
    r = client.post(f"/missions/{m.id}/exports", json={"kind": "snapshot", "t": 1, "feed_id": str(v.id)}, headers=h)
    assert r.status_code == 404 and r.json()["code"] == "FEED_NOT_FOUND"  # feed of a drone not in this mission
    ho = auth_headers(client, observer_user.email)
    assert client.post(f"/missions/{m.id}/exports", json={"kind": "snapshot", "t": 1, "feed_id": str(main.id)}, headers=ho).status_code == 403
