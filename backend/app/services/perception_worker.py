"""Run deployed ONNX models on SIMULATED drones' camera feeds (Sprint 8.2 deployment).

For every simulated drone that a `deployed` detection model targets and that
has an active SITL camera feed, one worker thread reads frames from the media
relay (RTSP via ffmpeg, PERCEPTION_FPS), runs the model at its per-model
confidence threshold and hands events to the existing detection ingest
(provider "onnx:<name>-v<version>"), so they appear in the detection feed,
the review queue, replay and reports exactly like other detections.

Real aircraft never run here: their inference runs on the companion computer
(companion/run_inference.py).
"""
from __future__ import annotations

import asyncio
import base64
import io
import logging
import os
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Iterator

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.core.config import get_settings

logger = logging.getLogger("dronematrx.perception")
FRAME_W, FRAME_H = 640, 360
MIN_EVENT_GAP_S = 1.0  # per drone + label: avoid flooding the review queue


@dataclass(frozen=True)
class Assignment:
    drone_id: str
    model_id: str
    model_path: str
    threshold: float
    provider: str
    feed_path: str


def rtsp_frames(path: str, fps: float, stop: threading.Event) -> Iterator[np.ndarray]:
    from app.services.exports.ffmpeg import ffmpeg_exe

    s = get_settings()
    base = s.MEDIAMTX_RTSP_URL.rstrip("/")
    if "://" in base and "@" not in base:
        scheme, rest = base.split("://", 1)
        base = f"{scheme}://{s.MEDIAMTX_USER}:{s.MEDIAMTX_PASS}@{rest}"
    cmd = [ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-rtsp_transport", "tcp", "-i", f"{base}/{path}", "-vf",
           f"fps={fps},scale={FRAME_W}:{FRAME_H}", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    n = FRAME_W * FRAME_H * 3
    try:
        while not stop.is_set():
            buf = p.stdout.read(n)
            if len(buf) < n:
                return
            yield np.frombuffer(buf, np.uint8).reshape(FRAME_H, FRAME_W, 3)
    finally:
        p.kill()


def crop_png(frame: np.ndarray, box, max_side: int = 128) -> str | None:
    from PIL import Image

    x1, y1, x2, y2 = (int(round(v)) for v in (box.x1, box.y1, box.x2, box.y2))
    if x2 - x1 < 2 or y2 - y1 < 2:
        return None
    img = Image.fromarray(frame[y1:y2, x1:x2])
    img.thumbnail((max_side, max_side))
    b = io.BytesIO()
    img.save(b, "PNG", optimize=True)
    return base64.b64encode(b.getvalue()).decode() if b.tell() < 190_000 else None


def events_for(frame: np.ndarray, result, a: Assignment, last: dict[str, float], now: float) -> list[dict]:
    out = []
    for box in result.boxes:
        if now - last.get(box.label, -1e9) < MIN_EVENT_GAP_S:
            continue
        last[box.label] = now
        ev = {"event_id": f"onnx-{uuid.uuid4().hex}", "drone_id": a.drone_id, "provider": a.provider, "label": box.label,
              "confidence": round(box.confidence, 4), "bbox": box.bbox_norm(result.frame_w, result.frame_h),
              "inferred_at": datetime.now(timezone.utc).isoformat(), "source": "simulation",
              "location_error": "ONNX detections have no camera-to-ground projection yet; location not computed"}
        png = crop_png(frame, box)
        if png:
            ev["thumbnail_png_b64"] = png
        out.append(ev)
    return out


class PerceptionWorker:
    def __init__(self, session_factory: sessionmaker, handle: Callable[[dict], Any], frames: Callable[[str, float, threading.Event], Iterator[np.ndarray]] = rtsp_frames):
        self.session_factory = session_factory
        self.handle = handle  # async DetectionService.handle
        self.frames = frames
        self.fps = get_settings().PERCEPTION_FPS
        self.threads: dict[Assignment, tuple[threading.Thread, threading.Event]] = {}
        self.stats: dict[str, dict] = {}
        self.loop: asyncio.AbstractEventLoop | None = None
        self._task: asyncio.Task | None = None

    def desired(self) -> set[Assignment]:
        from app.models.drone import Drone
        from app.models.mission_control import VideoSource
        from app.models.sprint7_8 import MlModel
        from app.services import model_mgmt

        from app.services import plugins

        out: set[Assignment] = set()
        with self.session_factory() as db:
            for m in db.execute(select(MlModel).where(MlModel.status == "deployed", MlModel.task == "detection")).scalars():
                if not plugins.is_enabled(db, m.organization_id, "onnx_perception"):
                    continue  # Settings › Plugins: perception switched off for this organization
                targets = [uuid.UUID(t) for t in (m.deployment or {}).get("targets", [])]
                if not targets:
                    continue
                drones = db.execute(select(Drone).where(Drone.id.in_(targets), Drone.simulated.is_(True), Drone.hardware.is_(False),
                                                        Drone.active.is_(True))).scalars().all()
                for d in drones:
                    v = db.execute(select(VideoSource).where(VideoSource.drone_id == d.id, VideoSource.active.is_(True),
                                                             VideoSource.kind == "sitl_camera")).scalars().first()
                    if v is not None:
                        out.add(Assignment(str(d.id), str(m.id), str(model_mgmt.abs_path(m)), m.confidence_threshold, f"onnx:{m.name}-v{m.version}"[:40], v.path))
        return out

    def reconcile(self) -> dict:
        want = self.desired()
        for a in list(self.threads):
            if a not in want:
                self.threads.pop(a)[1].set()
        for a in want - set(self.threads):
            stop = threading.Event()
            t = threading.Thread(target=self._run, args=(a, stop), name=f"perception-{a.drone_id[:8]}", daemon=True)
            self.threads[a] = (t, stop)
            t.start()
        return {"running": len(self.threads)}

    def _run(self, a: Assignment, stop: threading.Event) -> None:
        from app.services.perception import contract, pipeline

        st = self.stats.setdefault(a.drone_id, {"frames": 0, "events": 0, "errors": 0, "model": a.provider})
        try:
            pipe = pipeline.Pipeline(a.model_path, contract.inspect(a.model_path), confidence=a.threshold)
        except Exception as exc:
            st["errors"] += 1
            st["last_error"] = f"model load failed: {type(exc).__name__}"
            logger.exception("perception: cannot load %s", a.model_path)
            return
        last: dict[str, float] = {}
        while not stop.is_set():
            try:
                for frame in self.frames(a.feed_path, self.fps, stop):
                    r = pipe.run(frame)
                    st["frames"] += 1
                    st["last_ms"] = round(r.timings.total_ms, 1)
                    for ev in events_for(frame, r, a, last, time.monotonic()):
                        st["events"] += 1
                        self._emit(ev)
                    if stop.is_set():
                        return
            except Exception as exc:  # relay hiccup: retry, never crash the app
                st["errors"] += 1
                st["last_error"] = f"{type(exc).__name__}: {str(exc)[:120]}"
            stop.wait(3.0)  # stream ended or failed; reconnect

    def _emit(self, ev: dict) -> None:
        res = self.handle(ev)
        if asyncio.iscoroutine(res):
            if self.loop is None:
                asyncio.run(res)
            else:
                asyncio.run_coroutine_threadsafe(res, self.loop)

    async def start(self) -> None:
        self.loop = asyncio.get_running_loop()
        self._task = asyncio.create_task(self._loop())

    async def _loop(self) -> None:
        while True:
            try:
                await asyncio.to_thread(self.reconcile)
            except Exception:
                logger.exception("perception reconcile failed")
            await asyncio.sleep(5)

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
        for _t, stop in self.threads.values():
            stop.set()
        self.threads.clear()
