"""Sprint 8.2 model management: upload → validate → simulate → approve → deploy.

State machine (ml_models.status):

    uploaded ──validate──▶ validating ──▶ validation_failed
        │                       └────────▶ simulation_validated ──approve(ADMIN)──▶ ready_for_deployment
        │                                                                                │ deploy
        └──────────────── disable (any state) ──▶ disabled ◀──────────────────── deployed

* Upload (ADMIN): .onnx only, size-capped, stored under a server-generated
  name (never the client filename), sha256 recorded, duplicate content per
  organization refused. Structural contract check runs immediately; a model
  failing it is stored as validation_failed with the reason (kept for audit).
* Simulation validation runs the model on frames from a SITL camera
  recording. If no simulation recording exists the run is refused with a
  clear reason — synthetic noise is never passed off as simulation evidence.
* Deployment is simulation-first: simulated drones by default; hardware
  drones need an ADMIN and allow_hardware=true, and the result says the
  companion-side install is NOT TESTED on real hardware.
"""
from __future__ import annotations

import logging
import math
import subprocess
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.audit_log import AuditLog
from app.models.drone import Drone
from app.models.mission_control import VideoSource
from app.models.sprint7_8 import MlModel
from app.models.user import User
from app.services.perception import contract as pcontract
from app.services.perception import crop_stress, pipeline, postprocess, providers

logger = logging.getLogger("dronematrx.models")
BACKEND_DIR = Path(__file__).resolve().parents[2]
BUNDLED = {"name": "yolov8n-coco", "file": "bundled/yolov8n.onnx", "license": "AGPL-3.0 (Ultralytics)",
           "source": "github.com/ultralytics/assets releases v8.4.0 yolov8n.onnx"}
SIM_FRAMES = 12
SIM_MAX_P95_MS = 1000.0  # a model slower than 1 fps on the validation host is not deployable

# frames_provider(db, org_id) -> (frames, source_description); raises ModelError("NO_SIM_FRAMES") when none
FramesProvider = Callable[[Session, uuid.UUID], tuple[list[np.ndarray], str]]


class ModelError(Exception):
    def __init__(self, code: str, message: str, status: int = 409):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


def store_dir() -> Path:
    d = Path(get_settings().MODEL_STORE_DIR)
    return d if d.is_absolute() else BACKEND_DIR / d


def abs_path(m: MlModel) -> Path:
    root = store_dir().resolve()
    p = (root / m.file_path).resolve()
    if root not in p.parents:
        raise ModelError("BAD_PATH", "Model path escapes the model store", 500)
    return p


def view(m: MlModel) -> dict:
    return {"id": str(m.id), "name": m.name, "version": m.version, "task": m.task, "output_format": m.output_format,
            "original_filename": m.original_filename, "sha256": m.sha256, "size_bytes": m.size_bytes, "bundled": m.bundled,
            "status": m.status, "confidence_threshold": m.confidence_threshold, "labels": m.labels or [], "contract": m.contract or {},
            "validation": m.validation or {}, "deployment": m.deployment or {},
            "created_at": m.created_at.isoformat() if m.created_at else None, "updated_at": m.updated_at.isoformat() if m.updated_at else None}


def _audit(db: Session, user: User | None, action: str, m: MlModel, **meta) -> None:
    db.add(AuditLog(user_id=user.id if user else None, action=action, resource="ml_model", resource_id=str(m.id),
                    event_metadata={"organization_id": str(m.organization_id), "name": m.name, "version": m.version, "sha256": m.sha256, **meta}))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def get(db: Session, org_id: uuid.UUID, model_id: uuid.UUID) -> MlModel:
    m = db.get(MlModel, model_id)
    if m is None or m.organization_id != org_id:
        raise ModelError("MODEL_NOT_FOUND", "Model not found", 404)
    return m


def ensure_bundled(db: Session, org_id: uuid.UUID) -> MlModel | None:
    """Register the bundled YOLOv8n for this organization (once). Missing weights → None."""
    existing = db.execute(select(MlModel).where(MlModel.organization_id == org_id, MlModel.bundled.is_(True))).scalars().first()
    if existing:
        return existing
    path = store_dir() / BUNDLED["file"]
    if not path.exists():
        return None
    m = MlModel(organization_id=org_id, name=BUNDLED["name"], version=1, task="detection", output_format="yolov8",
                original_filename=path.name, file_path=BUNDLED["file"], sha256=pcontract.sha256_file(path), size_bytes=path.stat().st_size,
                bundled=True, status="uploaded", confidence_threshold=0.35, validation={}, deployment={})
    db.add(m)
    db.flush()
    _structural(m, path, "detection", None)
    m.validation = {**m.validation, "license": BUNDLED["license"], "source": BUNDLED["source"]}
    _audit(db, None, "model_registered_bundled", m)
    db.commit()
    db.refresh(m)
    return m


def listing(db: Session, org_id: uuid.UUID) -> list[MlModel]:
    ensure_bundled(db, org_id)
    return db.execute(select(MlModel).where(MlModel.organization_id == org_id).order_by(MlModel.bundled.desc(), MlModel.name, MlModel.version.desc())).scalars().all()


def _structural(m: MlModel, path: Path, task: str | None, labels: list[str] | None) -> bool:
    """Contract check + one ORT load + dry run on zeros. Sets status/validation."""
    res: dict = {"at": _now()}
    try:
        c = pcontract.inspect(path, task, labels)
        pipe = pipeline.Pipeline(str(path), c, confidence=m.confidence_threshold, class_map=None)
        out = pipe.session.run([c.output_name], {c.input_name: np.zeros(c.input_shape, dtype=np.float32)})[0]
        if not np.isfinite(out).all():
            raise pcontract.ContractError("non_finite", "Model produced NaN/Inf on a blank input")
        expect = c.num_classes + 4 if c.task == "detection" else c.num_classes
        if out.ndim < 2 or out.shape[1] != expect:
            raise pcontract.ContractError("output_shape", f"Runtime output {list(out.shape)} differs from the declared {c.output_shape}")
        res.update(passed=True, load_ms=round(pipe.load_ms, 1), providers=pipe.active_providers, runtime_output_shape=list(out.shape))
        m.task, m.output_format, m.labels, m.contract = c.task, c.output_format, c.labels, c.to_dict()
        if c.task == "classification" and not crop_stress.check_labels(c.labels):
            res["crop_stress_compatible"] = True
        ok = True
    except pcontract.ContractError as exc:
        res.update(passed=False, reason=exc.reason, detail=exc.detail)
        ok = False
    except Exception as exc:  # onnxruntime refused to load / run
        res.update(passed=False, reason="runtime_load_failed", detail=f"{type(exc).__name__}: {str(exc)[:300]}")
        ok = False
    m.validation = {**(m.validation or {}), "structural": res}
    m.status = "uploaded" if ok else "validation_failed"
    return ok


def upload(db: Session, user: User, filename: str, src, name: str, task: str | None, labels: list[str] | None, confidence: float) -> MlModel:
    s = get_settings()
    if not filename.lower().endswith(".onnx"):
        raise ModelError("BAD_EXTENSION", "Only .onnx model files are accepted", 415)
    if not 0 < confidence < 1:
        raise ModelError("BAD_THRESHOLD", "Confidence threshold must be between 0 and 1 (exclusive)", 422)
    name = name.strip()[:80]
    if not name:
        raise ModelError("NAME_REQUIRED", "Give the model a name", 422)
    limit = s.MODEL_MAX_UPLOAD_MB * 1024 * 1024
    rel = f"{user.organization_id}/{uuid.uuid4().hex}.onnx"  # server-generated: the client filename never reaches the filesystem
    dest = store_dir() / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    try:
        with open(dest, "wb") as f:
            while chunk := src.read(1 << 20):
                n += len(chunk)
                if n > limit:
                    raise ModelError("TOO_LARGE", f"Model exceeds the {s.MODEL_MAX_UPLOAD_MB} MB limit", 413)
                f.write(chunk)
        if n == 0:
            raise ModelError("EMPTY", "The uploaded file is empty", 422)
        digest = pcontract.sha256_file(dest)
        dup = db.execute(select(MlModel).where(MlModel.organization_id == user.organization_id, MlModel.sha256 == digest)).scalars().first()
        if dup:
            raise ModelError("DUPLICATE", f"This exact file is already registered as {dup.name} v{dup.version}", 409)
    except ModelError:
        dest.unlink(missing_ok=True)
        raise
    version = (db.execute(select(MlModel.version).where(MlModel.organization_id == user.organization_id, MlModel.name == name)
                          .order_by(MlModel.version.desc())).scalars().first() or 0) + 1
    m = MlModel(organization_id=user.organization_id, name=name, version=version, task=task or "detection", original_filename=Path(filename).name[:200],
                file_path=rel, sha256=digest, size_bytes=n, status="validating", confidence_threshold=confidence, labels=labels or [],
                uploaded_by=user.id, validation={}, deployment={})
    db.add(m)
    db.flush()
    _structural(m, dest, task, labels)
    _audit(db, user, "model_uploaded", m, passed=m.status != "validation_failed", filename=m.original_filename, size=n)
    db.commit()
    db.refresh(m)
    return m


# ---------------------------------------------------------------- simulation validation


def recorded_sim_frames(db: Session, org_id: uuid.UUID, n: int = SIM_FRAMES) -> tuple[list[np.ndarray], str]:
    """Frames from the newest SITL camera recording of a simulated drone (via the DVR)."""
    from PIL import Image

    from app.services.exports.ffmpeg import ffmpeg_exe
    from app.services.mission_control import video as videosvc

    feeds = db.execute(select(VideoSource).join(Drone, Drone.id == VideoSource.drone_id)
                       .where(VideoSource.organization_id == org_id, Drone.simulated.is_(True), VideoSource.kind == "sitl_camera")).scalars().all()
    best = None
    for v in feeds:
        try:
            segs = videosvc.recordings_for_path(v.path)
        except Exception:
            continue
        for sgm in segs:
            if best is None or str(sgm.get("start")) > str(best[1].get("start")):
                best = (v, sgm)
    if best is None:
        raise ModelError("NO_SIM_FRAMES", "No SITL camera recording is available. Start a simulation with recording enabled, then validate again.", 409)
    v, sgm = best
    dur = min(float(sgm.get("duration", 6)), 6.0)
    with tempfile.TemporaryDirectory(prefix="dmx-simval-") as tmp:
        clip = Path(tmp) / "c.mp4"
        videosvc.playback_to_file(v.path, str(sgm["start"]), dur, clip)
        subprocess.run([ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-i", str(clip), "-vf", f"fps={n / max(dur, 1):.3f}",
                        "-frames:v", str(n), str(Path(tmp) / "f%03d.png")], check=True, timeout=120)
        frames = [np.asarray(Image.open(p).convert("RGB")) for p in sorted(Path(tmp).glob("f*.png"))]
    if not frames:
        raise ModelError("NO_SIM_FRAMES", "The simulation recording produced no frames", 409)
    return frames, f"SITL camera recording '{v.label}' from {sgm['start']} ({len(frames)} frames)"


def simulate(db: Session, user: User, m: MlModel, frames_provider: FramesProvider | None = None) -> MlModel:
    if m.status in ("validation_failed", "disabled"):
        raise ModelError("NOT_VALIDATABLE", f"A model in state '{m.status}' cannot be simulation-validated", 409)
    if m.status == "deployed":
        raise ModelError("DEPLOYED", "Withdraw the model before re-validating it", 409)
    frames, source = (frames_provider or recorded_sim_frames)(db, m.organization_id)
    prev = m.status
    m.status = "validating"
    db.commit()
    res: dict = {"at": _now(), "frame_source": source, "frames": len(frames), "by": str(user.id)}
    try:
        c = pcontract.inspect(abs_path(m), m.task, m.labels or None)
        cmap = postprocess.COCO_MISSION_MAP if any(k in c.labels for k in postprocess.COCO_MISSION_MAP) else None
        pipe = pipeline.Pipeline(str(abs_path(m)), c, confidence=m.confidence_threshold, class_map=cmap)
        counts: dict[str, int] = {}
        for f in frames:
            r = pipe.run(f)
            for b in r.boxes:
                if not all(math.isfinite(v) for v in (b.x1, b.y1, b.x2, b.y2, b.confidence)):
                    raise ModelError("NON_FINITE", "Model produced non-finite boxes on simulation frames", 422)
                counts[b.label] = counts.get(b.label, 0) + 1
            for lab, _p in r.classes[:1]:
                counts[lab] = counts.get(lab, 0) + 1
        bench = pipeline.benchmark(pipe, frames, warmup=1, runs=max(len(frames), 10))
        res.update(detections_by_label=counts, benchmark=bench, class_mapping="COCO→person/vehicle" if cmap else "model labels",
                   host_note="Measured on the backend host, not on drone hardware (PROVISIONAL for Jetson / RPi targets)")
        if bench["total_ms"]["p95"] > SIM_MAX_P95_MS:
            res.update(passed=False, reason="too_slow", detail=f"p95 latency {bench['total_ms']['p95']} ms exceeds {SIM_MAX_P95_MS:.0f} ms")
        else:
            res["passed"] = True
    except ModelError as exc:
        res.update(passed=False, reason=exc.code.lower(), detail=exc.message)
    except Exception as exc:
        res.update(passed=False, reason="runtime_error", detail=f"{type(exc).__name__}: {str(exc)[:300]}")
    m.validation = {**(m.validation or {}), "simulation": res}
    m.status = "simulation_validated" if res["passed"] else ("validation_failed" if res.get("reason") != "too_slow" else prev)
    _audit(db, user, "model_simulation_validated" if res["passed"] else "model_simulation_failed", m, frame_source=source, reason=res.get("reason"))
    db.commit()
    db.refresh(m)
    return m


# ---------------------------------------------------------------- lifecycle


def approve(db: Session, user: User, m: MlModel) -> MlModel:
    if m.status != "simulation_validated":
        raise ModelError("NOT_SIM_VALIDATED", "Only a simulation-validated model can be approved for deployment", 409)
    m.status = "ready_for_deployment"
    m.validation = {**(m.validation or {}), "approval": {"by": str(user.id), "at": _now()}}
    _audit(db, user, "model_approved", m)
    db.commit()
    db.refresh(m)
    return m


def deploy(db: Session, user: User, m: MlModel, drone_ids: list[uuid.UUID], allow_hardware: bool) -> MlModel:
    if m.status not in ("ready_for_deployment", "deployed"):
        raise ModelError("NOT_APPROVED", "Approve the model (after simulation validation) before deploying", 409)
    if not drone_ids:
        raise ModelError("NO_TARGETS", "Choose at least one drone", 422)
    drones = db.execute(select(Drone).where(Drone.id.in_(drone_ids), Drone.organization_id == m.organization_id)).scalars().all()
    if len(drones) != len(set(drone_ids)):
        raise ModelError("DRONE_NOT_FOUND", "One or more drones were not found", 404)
    hw = [d for d in drones if d.hardware or not d.simulated]
    if hw and not allow_hardware:
        raise ModelError("HARDWARE_NOT_ALLOWED", f"{', '.join(d.name for d in hw)} {'is a' if len(hw) == 1 else 'are'} real aircraft; "
                         "simulation-first deployment requires explicit allow_hardware by an ADMIN", 409)
    if hw and user.role != "ADMIN":
        raise ModelError("ADMIN_REQUIRED", "Only an ADMIN can deploy a model to hardware", 403)
    targets = {str(d.id) for d in drones}
    # one active model per task per drone: withdraw these drones from other models
    for other in db.execute(select(MlModel).where(MlModel.organization_id == m.organization_id, MlModel.task == m.task, MlModel.id != m.id,
                                                  MlModel.status == "deployed")).scalars():
        rest = [t for t in (other.deployment or {}).get("targets", []) if t not in targets]
        other.deployment = {**other.deployment, "targets": rest}
        if not rest:
            other.status = "ready_for_deployment"
        _audit(db, user, "model_withdrawn", other, replaced_by=str(m.id), drones=sorted(targets))
    merged = sorted(set((m.deployment or {}).get("targets", [])) | targets)
    m.deployment = {"targets": merged, "deployed_at": _now(), "by": str(user.id),
                    "hardware_targets": sorted({str(d.id) for d in hw} | set((m.deployment or {}).get("hardware_targets", []))),
                    "hardware_note": "Companion install on hardware is NOT TESTED in this sprint" if hw else None}
    m.status = "deployed"
    _audit(db, user, "model_deployed", m, drones=sorted(targets), hardware=[str(d.id) for d in hw])
    db.commit()
    db.refresh(m)
    return m


def disable(db: Session, user: User, m: MlModel) -> MlModel:
    was = m.status
    m.status = "disabled"
    m.deployment = {**(m.deployment or {}), "targets": [], "withdrawn_at": _now()}
    _audit(db, user, "model_disabled", m, previous=was)
    db.commit()
    db.refresh(m)
    return m


def enable(db: Session, user: User, m: MlModel) -> MlModel:
    if m.status != "disabled":
        raise ModelError("NOT_DISABLED", "Model is not disabled", 409)
    ok = _structural(m, abs_path(m), m.task, m.labels or None)  # back to the start: must be re-validated in simulation
    _audit(db, user, "model_enabled", m, structural_passed=ok)
    db.commit()
    db.refresh(m)
    return m


def set_threshold(db: Session, user: User, m: MlModel, value: float) -> MlModel:
    if not 0 < value < 1:
        raise ModelError("BAD_THRESHOLD", "Confidence threshold must be between 0 and 1 (exclusive)", 422)
    old = m.confidence_threshold
    m.confidence_threshold = round(float(value), 3)
    _audit(db, user, "model_threshold_changed", m, old=old, new=m.confidence_threshold)
    db.commit()
    db.refresh(m)
    return m


def delete(db: Session, user: User, m: MlModel) -> None:
    if m.bundled:
        raise ModelError("BUNDLED", "The bundled model cannot be deleted (disable it instead)", 409)
    if m.status == "deployed":
        raise ModelError("DEPLOYED", "Withdraw (disable) the model before deleting it", 409)
    path = abs_path(m)
    _audit(db, user, "model_deleted", m, filename=m.original_filename)
    db.delete(m)
    db.commit()
    path.unlink(missing_ok=True)


def active_model_for(db: Session, drone_id: uuid.UUID, task: str = "detection") -> MlModel | None:
    for m in db.execute(select(MlModel).where(MlModel.status == "deployed", MlModel.task == task)).scalars():
        if str(drone_id) in (m.deployment or {}).get("targets", []):
            return m
    return None


def runtime_info() -> dict:
    import onnxruntime as ort

    ch = providers.choose()
    return {"onnxruntime": ort.__version__, "available_providers": ch.available, "selected": ch.providers, "target": ch.target,
            "skipped": ch.skipped, "crop_stress": {"status": crop_stress.STATUS, "reason": crop_stress.REASON,
                                                   "required_labels": list(crop_stress.REQUIRED_LABELS)},
            "upload_limit_mb": get_settings().MODEL_MAX_UPLOAD_MB}

