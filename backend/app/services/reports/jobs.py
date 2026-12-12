"""Mission report job: collect → JSON (schema-validated) → CSV → PDF → storage."""
from __future__ import annotations

import json
import tempfile
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.models.audit_log import AuditLog
from app.models.mission import Mission
from app.models.simulation import SimulationDroneInstance, SimulationSession
from app.models.sprint7_8 import MissionReport
from app.models.user import User
from app.services.jobs import Cancelled, runner
from app.services.replay import timeline
from app.services.reports import collect, csv_export, pdf, schema
from app.services.storage import StorageError, get_storage, object_key

CONTENT_TYPES = {"pdf": "application/pdf", "json": "application/json", "csv": "text/csv; charset=utf-8"}


class ReportError(Exception):
    def __init__(self, code: str, message: str, status: int = 409):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


def view(r: MissionReport) -> dict:
    return {"id": str(r.id), "mission_id": str(r.mission_id), "status": r.status, "progress": r.progress, "stage": r.stage,
            "sections": r.sections, "data_source": r.data_source, "error": r.error, "generation_ms": r.generation_ms,
            "artifacts": {k: {"size": v.get("size"), "content_type": v.get("content_type"), "sha256": v.get("sha256")} for k, v in (r.artifacts or {}).items()},
            "created_at": r.created_at.isoformat() if r.created_at else None, "completed_at": r.completed_at.isoformat() if r.completed_at else None}


def request_report(db: Session, user: User, mission_id: uuid.UUID, sections: list[str] | None) -> MissionReport:
    timeline.get_mission(db, user.organization_id, mission_id)  # org check (404 otherwise)
    bad = [s for s in (sections or []) if s not in schema.SECTIONS]
    if bad:
        raise ReportError("INVALID_SECTIONS", f"Unknown report sections: {', '.join(bad)}", 422)
    r = MissionReport(organization_id=user.organization_id, mission_id=mission_id, requested_by=user.id, status="queued",
                      sections=[s for s in schema.SECTIONS if s in (sections or schema.SECTIONS)], stage="queued")
    db.add(r)
    db.flush()
    db.add(AuditLog(user_id=user.id, action="report_requested", resource="mission_report", resource_id=str(r.id),
                    event_metadata={"mission_id": str(mission_id), "organization_id": str(user.organization_id), "sections": r.sections}))
    db.commit()
    db.refresh(r)
    return r


def _sim_status(db: Session, mission_id: uuid.UUID) -> dict[str, str]:
    out: dict[str, str] = {}
    q = select(SimulationDroneInstance).join(SimulationSession).where(SimulationSession.mission_id == mission_id)
    for inst in db.execute(q.order_by(SimulationSession.created_at)).scalars():
        out[str(inst.drone_id)] = f"simulation: {inst.state}" + (f" ({inst.failure_reason})" if inst.failure_reason else "")
    return out


def generate(session_factory: sessionmaker, report_id: uuid.UUID, cancel: threading.Event | None = None, list_segments=None) -> None:
    cancel = cancel or threading.Event()
    t0 = time.perf_counter()

    def step(db: Session, r: MissionReport, progress: int, stage: str) -> None:
        if cancel.is_set():
            raise Cancelled()
        r.progress, r.stage, r.status = progress, stage, "running"
        db.commit()

    with session_factory() as db:
        r = db.get(MissionReport, report_id)
        if r is None:
            return
        try:
            step(db, r, 5, "collecting mission data")
            ds = timeline.build(db, r.organization_id, r.mission_id, max_points=200000, include_video=False, list_segments=list_segments)
            mission = db.get(Mission, r.mission_id)
            doc = collect.build_document(ds, str(r.id), mission.config or {}, r.sections, _sim_status(db, r.mission_id))
            step(db, r, 30, "validating JSON against schema")
            try:
                schema.validate(doc)
            except ValidationError as exc:
                raise ReportError("SCHEMA_VALIDATION_FAILED", f"Report data failed schema validation: {exc.error_count()} error(s): "
                                  f"{exc.errors()[0]['loc']} {exc.errors()[0]['msg']}", 500) from exc
            r.data_source = doc["summary"]["data_source"]
            store = get_storage()
            artifacts: dict[str, dict] = {}

            def put(name: str, data: bytes, ctype: str) -> None:
                o = store.put_bytes(object_key(r.organization_id, r.mission_id, r.id, name), data, ctype)
                artifacts[name] = {"key": o.key, "size": o.size, "sha256": o.sha256, "content_type": ctype}

            put("mission_report.json", json.dumps(doc, indent=1, ensure_ascii=False).encode(), CONTENT_TYPES["json"])
            put("mission_report.schema.json", json.dumps(schema.json_schema(), indent=1).encode(), CONTENT_TYPES["json"])
            step(db, r, 45, "writing CSV tables")
            for name, data in csv_export.tables(ds, doc).items():
                put(name, data, CONTENT_TYPES["csv"])
            step(db, r, 60, "rendering PDF")
            with tempfile.TemporaryDirectory(prefix="dmx-report-") as tmp:
                p = Path(tmp) / "mission_report.pdf"
                pdf.render(doc, p)
                step(db, r, 90, "uploading PDF")
                o = store.put_file(object_key(r.organization_id, r.mission_id, r.id, "mission_report.pdf"), p, CONTENT_TYPES["pdf"])
                artifacts["mission_report.pdf"] = {"key": o.key, "size": o.size, "sha256": o.sha256, "content_type": CONTENT_TYPES["pdf"]}
            r.artifacts = artifacts
            r.status, r.progress, r.stage = "completed", 100, "completed"
        except Cancelled:
            r.status, r.stage, r.error = "cancelled", "cancelled", "Cancelled by the operator"
        except timeline.ReplayError as exc:
            r.status, r.stage, r.error = "failed", "failed", exc.message
        except ReportError as exc:
            r.status, r.stage, r.error = "failed", "failed", exc.message
        except StorageError as exc:
            r.status, r.stage, r.error = "failed", "failed", f"Could not store the report: {exc}"
        except Exception as exc:  # report the failure instead of leaving the job hanging
            r.status, r.stage, r.error = "failed", "failed", f"Unexpected error while generating the report ({type(exc).__name__})"
            raise
        finally:
            r.generation_ms = round((time.perf_counter() - t0) * 1000, 1)
            r.completed_at = datetime.now(timezone.utc)
            db.commit()


def start(session_factory: sessionmaker, report_id: uuid.UUID) -> None:
    runner.submit(str(report_id), lambda ev: generate(session_factory, report_id, ev))


def get(db: Session, org_id: uuid.UUID, report_id: uuid.UUID) -> MissionReport:
    r = db.get(MissionReport, report_id)
    if r is None or r.organization_id != org_id:
        raise ReportError("REPORT_NOT_FOUND", "Report not found", 404)
    return r
