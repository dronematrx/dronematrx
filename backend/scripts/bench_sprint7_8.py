"""Sprint 7 & 8 benchmarks — measured on THIS host, never estimated.

    venv/Scripts/python.exe scripts/bench_sprint7_8.py

Writes documents/sprint7/benchmarks.json and documents/sprint8/benchmarks.json.
Database work runs in the dronematrx_test database inside a transaction that
is rolled back. Targets the host cannot measure (Jetson Nano, Raspberry Pi 4)
are reported as NOT TESTED, with no numbers.
"""
from __future__ import annotations

import json
import os
import platform
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

os.environ.setdefault("TELEMETRY_SIMULATOR_ENABLED", "false")
BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
sys.path.insert(0, str(BACKEND))

import numpy as np  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.core.config import get_settings  # noqa: E402


def host() -> dict:
    import onnxruntime as ort

    return {"machine": platform.machine(), "system": f"{platform.system()} {platform.release()}", "processor": platform.processor()[:80],
            "cpu_count": os.cpu_count(), "python": platform.python_version(), "onnxruntime": ort.__version__}


def pct(xs, q):
    s = sorted(xs)
    return round(s[min(len(s) - 1, int(round(q * (len(s) - 1))))], 3)


# ---------------------------------------------------------------- Sprint 7


def bench_replay_and_report(n_drones: int = 10, duration_s: int = 3600) -> dict:
    from app.models import Organization
    from app.services.replay import sync, timeline
    from app.services.reports import collect, csv_export, pdf, schema
    from tests.s78_support import seed_mission

    url = get_settings().DATABASE_URL.rsplit("/", 1)[0] + "/dronematrx_test"
    eng = create_engine(url, future=True)
    conn = eng.connect()
    tx = conn.begin()
    try:
        # Schema as in tests/conftest.py (incl. the telemetry hypertable), created inside the
        # transaction: Postgres DDL is transactional, so the final rollback leaves the DB untouched.
        from sqlalchemy import text

        from app.db.base import Base

        for ext in ("postgis", "pgcrypto", "timescaledb"):
            conn.execute(text(f"CREATE EXTENSION IF NOT EXISTS {ext}"))
        Base.metadata.create_all(conn)
        conn.execute(text("SELECT create_hypertable('drone_telemetry', by_range('timestamp', INTERVAL '1 day'), if_not_exists => TRUE)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_drone_telemetry_drone_time ON drone_telemetry (drone_id, timestamp DESC)"))
        db = Session(bind=conn, join_transaction_mode="create_savepoint")
        org = Organization(name="bench", slug=f"bench-{time.time_ns()}")
        db.add(org)
        db.commit()
        t = time.perf_counter()
        m, _ = seed_mission(db, org, n_drones=n_drones, duration_s=duration_s, gap=(1200, 1230), with_detections=200)
        seed_s = time.perf_counter() - t
        t = time.perf_counter()
        ds = timeline.build(db, org.id, m.id, max_points=200000, include_video=False)
        build_s = time.perf_counter() - t
        samples = sum(len(v) for v in ds["tracks"].values())
        # interpolation cost per UI frame (all drones)
        tracks = {k: [sync.Sample(p[0], p[1], p[2], p[3], p[5], p[6]) for p in v] for k, v in ds["tracks"].items()}
        ts = np.linspace(0, duration_s, 2000)
        t = time.perf_counter()
        for x in ts:
            for tr in tracks.values():
                sync.interpolate(tr, float(x))
        frame_ms = (time.perf_counter() - t) * 1000 / len(ts)
        # report: JSON + schema validation + CSV + PDF
        t = time.perf_counter()
        doc = collect.build_document(ds, "bench", m.config or {}, list(schema.SECTIONS), {})
        schema.validate(doc)
        t_doc = time.perf_counter() - t
        t = time.perf_counter()
        tables = csv_export.tables(ds, doc)
        t_csv = time.perf_counter() - t
        with tempfile.TemporaryDirectory() as tmp:
            t = time.perf_counter()
            pdf.render(doc, Path(tmp) / "r.pdf")
            t_pdf = time.perf_counter() - t
            pdf_bytes = (Path(tmp) / "r.pdf").stat().st_size
        total = t_doc + t_csv + t_pdf
        return {
            "dataset": {"drones": n_drones, "duration_s": duration_s, "telemetry_samples": samples, "events": len(ds["events"]), "detections": len(ds["detections"]),
                        "seed_s": round(seed_s, 2)},
            "replay_dataset_build_s": round(build_s, 3),
            "replay_interpolation_ms_per_frame_all_drones": round(frame_ms, 4),
            "report": {"json_and_schema_s": round(t_doc, 3), "csv_s": round(t_csv, 3), "pdf_render_s": round(t_pdf, 3), "total_s": round(total, 3),
                       "pdf_bytes": pdf_bytes, "csv_bytes": sum(len(v) for v in tables.values()), "target_s": 90, "pass": total < 90},
        }
    finally:
        tx.rollback()
        conn.close()
        eng.dispose()


def bench_clip(duration_s: int = 300) -> dict:
    from app.services.exports import ffmpeg
    from app.services.exports.jobs import clip_args, snapshot_args

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        t = time.perf_counter()
        for name, src in (("main.mp4", "testsrc2=size=1280x720:rate=30"), ("pip.mp4", "smptebars=size=1280x720:rate=30")):
            subprocess.run([ffmpeg.ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", src, "-t", str(duration_s),
                            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(tmp / name)], check=True)
        synth_s = time.perf_counter() - t
        progress = []
        t = time.perf_counter()
        ffmpeg.run(clip_args(tmp / "main.mp4", tmp / "pip.mp4", tmp / "out.mp4", duration_s, "top-right"), duration_s=duration_s,
                   on_progress=lambda f: progress.append(round(f, 3)))
        clip_s = time.perf_counter() - t
        t = time.perf_counter()
        ffmpeg.run(snapshot_args(tmp / "main.mp4", tmp / "pip.mp4", tmp / "s.png", "top-right"))
        snap_s = time.perf_counter() - t
        # cancellation latency
        ev = threading.Event()
        threading.Timer(2.0, ev.set).start()
        t = time.perf_counter()
        try:
            ffmpeg.run(clip_args(tmp / "main.mp4", tmp / "pip.mp4", tmp / "c.mp4", duration_s, "top-right"), duration_s=duration_s, cancel=ev)
            cancel_ms = None
        except Exception:
            cancel_ms = round((time.perf_counter() - t - 2.0) * 1000, 1)
        return {"input": f"2 × {duration_s} s synthetic 1280x720@30 H.264 (testsrc2 + smptebars)", "synthesis_s": round(synth_s, 1),
                "clip_with_pip_s": round(clip_s, 2), "realtime_factor": round(duration_s / clip_s, 1), "output_mb": round((tmp / "out.mp4").stat().st_size / 1e6, 1),
                "progress_updates": len(progress), "snapshot_png_s": round(snap_s, 3), "cancel_to_exit_ms": cancel_ms,
                "note": "DVR fetch time (MediaMTX playback over loopback) not included; measured separately only when the simulation stack is running"}


# ---------------------------------------------------------------- Sprint 8


def bench_onnx() -> dict:
    from app.services.perception import contract, pipeline

    path = BACKEND / "model_store" / "bundled" / "yolov8n.onnx"
    if not path.exists():
        return {"status": "NOT TESTED", "reason": "yolov8n.onnx not present"}
    c = contract.inspect(path)
    loads = []
    for _ in range(5):
        loads.append(pipeline.Pipeline(str(path), c).load_ms)
    out = {"model": "yolov8n.onnx (COCO, 640x640, opset %d)" % c.opset, "sha256": c.sha256, "load_ms": {"p50": pct(loads, 0.5), "max": round(max(loads), 1)},
           "load_target_ms": 5000, "runs": {}}
    frames = pipeline.synthetic_frames(4, 1280, 720)
    for label, threads in (("all_cores", None), ("4_threads", 4), ("2_threads", 2)):
        p = pipeline.Pipeline(str(path), c, threads=threads)
        out["runs"][label] = pipeline.benchmark(p, frames, warmup=5, runs=60)
    sample = BACKEND / "model_store" / "samples" / "bus.jpg"
    if sample.exists():
        from PIL import Image

        r = pipeline.Pipeline(str(path), c, confidence=0.5).run(Image.open(sample))
        out["sanity_bus_jpg"] = sorted(f"{b.label}:{b.confidence:.2f}" for b in r.boxes)
    out["targets"] = {
        "jetson_nano": {"status": "NOT TESTED", "target_fps": 5, "reason": "no Jetson Nano available; run companion/run_inference.py --benchmark on the device"},
        "raspberry_pi_4": {"status": "NOT TESTED", "target_fps": 2, "reason": "no Raspberry Pi 4 available; run companion/run_inference.py --benchmark on the device"},
        "laptop_cpu": {"status": "PROVISIONAL", "note": "x86 laptop CPU; not representative of ARM companion computers"},
    }
    return out


def bench_geofence(n_drones: int = 100) -> dict:
    from app.services.safety import monitor as mon
    from app.services.safety.zones import Site, ZoneSet, nearest_feasible
    from tests.s78_support import LAT0, LON0, square

    d = 1 / 111_320
    rows = [{"id": "inc", "name": "ops", "type": "inclusion", "geometry": square(LAT0, LON0, 2000), "altitude_min": 0, "altitude_max": 120}]
    for i in range(20):
        rows.append({"id": f"z{i}", "name": f"z{i}", "type": "nfz" if i % 2 else "exclusion",
                     "geometry": square(LAT0 + ((i * 7) % 30 - 15) * 100 * d, LON0 + ((i * 11) % 30 - 15) * 100 * d, 60), "altitude_min": 0, "altitude_max": 60})
    zs = ZoneSet.from_geojson(rows)
    m = mon.SafetyMonitor(mon.Settings())
    rng = np.random.default_rng(1)
    ticks = []
    detect = []
    for k in range(60):
        snaps = [mon.Snapshot(f"d{i}", "o", f"D{i}", "simulation", LAT0 + float(rng.uniform(-1500, 1500)) * d, LON0 + float(rng.uniform(-1500, 1500)) * d,
                              40.0, 80.0, True, "AUTO", 0.2, 12, 25, received_at=float(k) - 0.2) for i in range(n_drones)]
        t = time.perf_counter()
        ev, _ = m.step(float(k), snaps, {"o": zs}, {"o": mon.Policy()}, {"o": []})
        ticks.append((time.perf_counter() - t) * 1000)
        detect += [e.details["detection_latency_s"] for e in ev if e.kind == "geofence_breach"]
    sites = [Site(f"s{i}", f"S{i}", LAT0 + float(rng.uniform(-1800, 1800)) * d, LON0 + float(rng.uniform(-1800, 1800)) * d, "primary") for i in range(1000)]
    sel = [nearest_feasible(LAT0 + float(rng.uniform(-1000, 1000)) * d, LON0 + float(rng.uniform(-1000, 1000)) * d, sites, zs, 5000, 8).elapsed_ms for _ in range(200)]
    return {"monitor": {"drones": n_drones, "zones": len(rows), "tick_ms": {"p50": pct(ticks, 0.5), "p95": pct(ticks, 0.95), "max": round(max(ticks), 3)},
                        "check_hz": 1.0, "breaches_detected": len(detect),
                        "detection_latency_s": {"max": max(detect) if detect else None,
                                                "bound": "≤ 1 tick (1.0 s) after the telemetry frame arrives + evaluation time"},
                        "target": "breach detected within 1 s", "pass": bool(detect) and max(detect) <= 1.0 and max(ticks) < 100},
            "site_selection": {"sites": 1000, "zones": len(rows), "ms": {"p50": pct(sel, 0.5), "p95": pct(sel, 0.95), "max": round(max(sel), 3)},
                               "target_ms": 100, "pass": max(sel) < 100}}


SECTIONS = {"replay_and_report": lambda: bench_replay_and_report(), "clip_export": lambda: bench_clip(),
            "onnx": lambda: bench_onnx(), "safety": lambda: bench_geofence()}


def _run_section(name: str) -> dict:
    """Each section runs in its own process so one heavy section (the 10-drone x 1 h
    dataset) cannot starve the next (the clip encoder) of memory on a small machine."""
    r = subprocess.run([sys.executable, __file__, "--section", name], capture_output=True, text=True, encoding="utf-8")
    if r.returncode != 0:
        return {"status": "FAILED", "error": (r.stderr or r.stdout).strip()[-600:]}
    return json.loads(r.stdout.strip().splitlines()[-1])


def main() -> None:
    if len(sys.argv) == 3 and sys.argv[1] == "--section":
        print(json.dumps(SECTIONS[sys.argv[2]]()))
        return
    h = host()
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    s7 = {"measured_at": now, "host": h}
    s8 = {"measured_at": now, "host": h}
    for target, name in ((s7, "replay_and_report"), (s7, "clip_export"), (s8, "onnx"), (s8, "safety")):
        print(f"{name} ...", flush=True)
        target[name] = _run_section(name)
    for name, data in (("sprint7", s7), ("sprint8", s8)):
        out = ROOT / "documents" / name / "benchmarks.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
        print(f"wrote {out}")
    print(json.dumps({"s7": s7, "s8": s8}, indent=1))


if __name__ == "__main__":
    main()
