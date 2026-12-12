"""Clip / snapshot export jobs.

A request names mission-relative times (seconds since the replay t0, the same
axis the replay UI uses), a main feed and an optional picture-in-picture feed.
The job fetches the recorded range from the DVR (MediaMTX playback) into a
private temp dir, composites with ffmpeg, uploads to object storage and always
deletes the temp dir. Missing PiP video does not fail a clip: it is exported
without the inset and the result says so.
"""
from __future__ import annotations

import logging
import shutil
import tempfile
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.models.audit_log import AuditLog
from app.models.mission_control import VideoSource
from app.models.sprint7_8 import MediaExport
from app.models.user import User
from app.services.exports import ffmpeg
from app.services.jobs import Cancelled, runner
from app.services.mission_control import video as videosvc
from app.services.replay import timeline
from app.services.storage import StorageError, get_storage, object_key

log = logging.getLogger("dronematrx.exports")

PIP_POSITIONS = {"top-right": "W-w-16:16", "top-left": "16:16", "bottom-right": "W-w-16:H-h-16", "bottom-left": "16:H-h-16"}
SNAPSHOT_FETCH_S = 2.0

# fetch(path, start_iso, duration_s, dest) -> bytes written; raises VideoError
Fetch = Callable[[str, str, float, Path], int]


class ExportError(Exception):
    def __init__(self, code: str, message: str, status: int = 409):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


def view(e: MediaExport) -> dict:
    return {"id": str(e.id), "mission_id": str(e.mission_id), "kind": e.kind, "status": e.status, "progress": e.progress,
            "start_at": e.start_at.isoformat(), "end_at": e.end_at.isoformat() if e.end_at else None, "params": e.params,
            "size_bytes": e.size_bytes, "result": e.result or {}, "error": e.error, "filename": e.storage_key.rsplit("/", 1)[-1] if e.storage_key else None,
            "created_at": e.created_at.isoformat() if e.created_at else None, "completed_at": e.completed_at.isoformat() if e.completed_at else None}


def _feed(db: Session, org_id: uuid.UUID, feed_id: str | None, allowed_drones: set[uuid.UUID]) -> VideoSource | None:
    if not feed_id:
        return None
    try:
        v = db.get(VideoSource, uuid.UUID(str(feed_id)))
    except ValueError:
        v = None
    if v is None or v.organization_id != org_id or (allowed_drones and v.drone_id not in allowed_drones):
        raise ExportError("FEED_NOT_FOUND", "Video feed not found for this mission", 404)
    return v


def request_export(db: Session, user: User, mission_id: uuid.UUID, kind: str, t: float, duration_s: float | None,
                   feed_id: str, pip_feed_id: str | None = None, pip_position: str = "top-right") -> MediaExport:
    mission = timeline.get_mission(db, user.organization_id, mission_id)
    drones = timeline.mission_drone_ids(db, mission)
    window = timeline.mission_window(db, mission, drones)
    if window is None:
        raise ExportError("NO_RECORDED_DATA", "This mission has no recorded time window", 409)
    t0, end = window
    span = (end - t0).total_seconds()
    if kind not in ("clip", "snapshot"):
        raise ExportError("INVALID_KIND", "kind must be clip or snapshot", 422)
    if pip_position not in PIP_POSITIONS:
        raise ExportError("INVALID_PIP_POSITION", f"pip_position must be one of {', '.join(PIP_POSITIONS)}", 422)
    if t < 0 or t > span:
        raise ExportError("OUT_OF_RANGE", f"Time must be within the mission (0–{span:.0f} s)", 422)
    if kind == "clip":
        mx = get_settings().CLIP_MAX_DURATION_S
        if duration_s is None or duration_s <= 0 or duration_s > mx:
            raise ExportError("INVALID_DURATION", f"Clip duration must be between 0 and {mx:.0f} s", 422)
        duration_s = min(duration_s, span - t)  # never past the end of the mission
        if duration_s < 0.5:
            raise ExportError("OUT_OF_RANGE", "The clip would start at the very end of the mission", 422)
    main = _feed(db, user.organization_id, feed_id, drones)
    if main is None:
        raise ExportError("FEED_REQUIRED", "Choose the main video feed", 422)
    pip = _feed(db, user.organization_id, pip_feed_id, drones)
    if pip is not None and pip.id == main.id:
        raise ExportError("PIP_SAME_FEED", "The inset must be a different feed from the main video", 422)
    start_at = t0 + timedelta(seconds=t)
    e = MediaExport(organization_id=user.organization_id, mission_id=mission_id, requested_by=user.id, kind=kind, status="queued",
                    start_at=start_at, end_at=start_at + timedelta(seconds=duration_s) if kind == "clip" else None,
                    params={"t": t, "duration_s": duration_s if kind == "clip" else None, "feed_id": str(main.id),
                            "pip_feed_id": str(pip.id) if pip else None, "pip_position": pip_position})
    db.add(e)
    db.flush()
    db.add(AuditLog(user_id=user.id, action=f"{kind}_export_requested", resource="media_export", resource_id=str(e.id),
                    event_metadata={"mission_id": str(mission_id), "organization_id": str(user.organization_id), **e.params}))
    db.commit()
    db.refresh(e)
    return e


def _iso(d: datetime) -> str:
    return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _fetch_default(path: str, start: str, duration_s: float, dest: Path) -> int:
    return videosvc.playback_to_file(path, start, duration_s, dest)


def _work_dir() -> str | None:
    d = get_settings().EXPORT_WORK_DIR
    if d:
        Path(d).mkdir(parents=True, exist_ok=True)
        return d
    return None


def clip_args(main: Path, pip: Path | None, out: Path, duration_s: float, position: str) -> list[str]:
    a = ["-i", str(main)]
    if pip is not None:
        a += ["-i", str(pip), "-filter_complex",
              f"[1:v]scale=trunc(iw/4/2)*2:-2[p];[0:v][p]overlay={PIP_POSITIONS[position]}:eof_action=pass:shortest=0[v]", "-map", "[v]"]
    else:
        a += ["-map", "0:v:0"]
    return a + ["-t", f"{duration_s:.3f}", "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p",
                "-movflags", "+faststart", str(out)]


def snapshot_args(main: Path, pip: Path | None, out: Path, position: str) -> list[str]:
    a = ["-i", str(main)]
    if pip is not None:
        a += ["-i", str(pip), "-filter_complex", f"[1:v]scale=trunc(iw/4/2)*2:-2[p];[0:v][p]overlay={PIP_POSITIONS[position]}[v]", "-map", "[v]"]
    else:
        a += ["-map", "0:v:0"]
    return a + ["-frames:v", "1", "-update", "1", "-c:v", "png", str(out)]


def _remove_dir(path: Path) -> None:
    """Delete a job's temp directory. Windows can hold a just-killed process's file
    handles for a moment, so retry briefly; log (never silently ignore) a leftover."""
    for attempt in range(5):
        shutil.rmtree(path, ignore_errors=True)
        if not path.exists():
            return
        time.sleep(0.2 * (attempt + 1))
    log.warning("export temp directory could not be removed: %s", path)


def generate(session_factory: sessionmaker, export_id: uuid.UUID, cancel: threading.Event | None = None, fetch: Fetch | None = None) -> None:
    cancel = cancel or threading.Event()
    fetch = fetch or _fetch_default
    t_start = time.perf_counter()
    with session_factory() as db:
        e = db.get(MediaExport, export_id)
        if e is None:
            return
        tmp = Path(tempfile.mkdtemp(prefix="dmx-export-", dir=_work_dir()))
        result: dict = {"missing": []}

        def progress(p: int) -> None:
            if cancel.is_set():
                raise Cancelled()
            e.status, e.progress = "running", max(e.progress or 0, min(99, p))
            db.commit()

        try:
            progress(2)
            p = e.params
            main_v, pip_v = db.get(VideoSource, uuid.UUID(p["feed_id"])), db.get(VideoSource, uuid.UUID(p["pip_feed_id"])) if p.get("pip_feed_id") else None
            if main_v is None:
                raise ExportError("FEED_NOT_FOUND", "The main video feed no longer exists", 404)
            dur = float(p["duration_s"]) if e.kind == "clip" else SNAPSHOT_FETCH_S
            start = _iso(e.start_at)
            try:
                fetch(main_v.path, start, dur, tmp / "main.mp4")
            except videosvc.VideoError as exc:
                raise ExportError(exc.code, f"Main feed: {exc.message}", exc.status) from exc
            progress(15)
            pip_file = None
            if pip_v is not None:
                try:
                    fetch(pip_v.path, start, dur, tmp / "pip.mp4")
                    pip_file = tmp / "pip.mp4"
                except videosvc.VideoError as exc:
                    result["missing"].append(f"picture-in-picture feed '{pip_v.label}': {exc.message}")
            progress(25)
            if e.kind == "clip":
                out = tmp / f"clip_{e.start_at:%Y%m%dT%H%M%S}_{int(dur)}s.mp4"
                ffmpeg.run(clip_args(tmp / "main.mp4", pip_file, out, dur, p.get("pip_position", "top-right")), duration_s=dur,
                           on_progress=lambda f: progress(25 + int(f * 65)), cancel=cancel)
                ctype = "video/mp4"
            else:
                out = tmp / f"snapshot_{e.start_at:%Y%m%dT%H%M%S}.png"
                ffmpeg.run(snapshot_args(tmp / "main.mp4", pip_file, out, p.get("pip_position", "top-right")), cancel=cancel)
                ctype = "image/png"
            if not out.exists() or out.stat().st_size == 0:
                raise ExportError("EMPTY_OUTPUT", "ffmpeg produced no output (the recording may not cover that time)", 502)
            progress(92)
            o = get_storage().put_file(object_key(e.organization_id, e.mission_id, e.id, out.name), out, ctype)
            e.storage_key, e.size_bytes = o.key, o.size
            result.update({"sha256": o.sha256, "duration_s": dur if e.kind == "clip" else None, "pip": pip_file is not None})
            e.status, e.progress = "completed", 100
        except Cancelled:
            e.status, e.error = "cancelled", "Cancelled by the operator"
        except ExportError as exc:
            e.status, e.error = "failed", exc.message
        except ffmpeg.FfmpegError as exc:
            e.status, e.error = "failed", str(exc)
        except StorageError as exc:
            e.status, e.error = "failed", f"Could not store the export: {exc}"
        except Exception as exc:
            e.status, e.error = "failed", f"Unexpected error during export ({type(exc).__name__})"
            raise
        finally:
            _remove_dir(tmp)  # temp files never outlive the job
            result["elapsed_s"] = round(time.perf_counter() - t_start, 2)
            e.result = result
            e.completed_at = datetime.now(timezone.utc)
            db.commit()


def start(session_factory: sessionmaker, export_id: uuid.UUID) -> None:
    runner.submit(str(export_id), lambda ev: generate(session_factory, export_id, ev))


def cancel(db: Session, org_id: uuid.UUID, export_id: uuid.UUID) -> MediaExport:
    e = get(db, org_id, export_id)
    if e.status in ("queued", "running"):
        if not runner.cancel(str(e.id)) and e.status == "queued":
            e.status, e.error = "cancelled", "Cancelled by the operator"
            db.commit()
    return e


def get(db: Session, org_id: uuid.UUID, export_id: uuid.UUID) -> MediaExport:
    e = db.get(MediaExport, export_id)
    if e is None or e.organization_id != org_id:
        raise ExportError("EXPORT_NOT_FOUND", "Export not found", 404)
    return e
