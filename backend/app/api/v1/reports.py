"""Public report endpoints: generate, follow, download."""
from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1.deps import Principal, Require, client_ip
from app.api.v1.errors import PublicError
from app.api.v1.schemas import Item, Page, Paging, ReportIn, ReportOut, errors, order_by, paginate
from app.db.session import SessionLocal, get_db
from app.models.sprint7_8 import MissionReport
from app.repositories.audit_repository import AuditRepository
from app.services.mission_service import MissionService
from app.services.replay import timeline
from app.services.reports import jobs
from app.services.storage import StorageError, get_storage

router = APIRouter(tags=["Reports"])
can_view, can_create = Require("missions.view"), Require("reports.create")
can_generate = Require("reports.create", sensitive=True)
ReportStatus = Literal["queued", "running", "completed", "failed", "cancelled"]
SORT = {"created_at": MissionReport.created_at, "completed_at": MissionReport.completed_at, "status": MissionReport.status}
FORMATS = {"pdf": "mission_report.pdf", "json": "mission_report.json"}


def _out(r: MissionReport) -> ReportOut:
    return ReportOut(id=r.id, mission_id=r.mission_id, status=r.status, progress=r.progress, sections=r.sections or [], data_source=r.data_source,
                     error=r.error, created_at=r.created_at, completed_at=r.completed_at,
                     files=[{"name": n, "content_type": a.get("content_type"), "size_bytes": a.get("size"), "sha256": a.get("sha256")}
                            for n, a in sorted((r.artifacts or {}).items())])


@router.post("/missions/{mission_id}/reports", status_code=202, response_model=Item[ReportOut], responses=errors(404, 409),
             summary="Generate a mission report")
def create_report(mission_id: uuid.UUID, response: Response, body: ReportIn | None = None, p: Principal = Depends(can_generate),
                  db: Session = Depends(get_db)):
    """Runs in the background: poll the report until `status` is `completed`.
    The mission must have been started at least once."""
    m = MissionService(db).get_mission(mission_id, p.organization_id)
    if timeline.mission_window(db, m, timeline.mission_drone_ids(db, m)) is None:
        raise PublicError(409, "NO_RECORDED_DATA", "This mission was never started, so there is nothing to report")
    r = jobs.request_report(db, p.user, mission_id, body.sections if body else None)
    out = _out(r)
    jobs.start(SessionLocal, r.id)
    response.headers["Location"] = f"/api/v1/reports/{out.id}"
    return Item(data=out)


def _list(db: Session, p: Principal, paging: Paging, sort: str, mission_id: uuid.UUID | None, status: str | None) -> Page[ReportOut]:
    stmt = select(MissionReport).where(MissionReport.organization_id == p.organization_id)
    if mission_id:
        stmt = stmt.where(MissionReport.mission_id == mission_id)
    if status:
        stmt = stmt.where(MissionReport.status == status)
    rows, total = paginate(db, stmt.order_by(*order_by(sort, SORT, MissionReport.id)), paging)
    return Page(data=[_out(r) for (r,) in rows], pagination=paging.meta(total))


@router.get("/missions/{mission_id}/reports", response_model=Page[ReportOut], responses=errors(404), summary="List a mission's reports")
def mission_reports(mission_id: uuid.UUID, paging: Paging = Depends(), p: Principal = Depends(can_view), db: Session = Depends(get_db)):
    MissionService(db).get_mission(mission_id, p.organization_id)
    return _list(db, p, paging, "-created_at", mission_id, None)


@router.get("/reports", response_model=Page[ReportOut], responses=errors(), summary="List reports")
def list_reports(paging: Paging = Depends(), p: Principal = Depends(can_view), db: Session = Depends(get_db), mission_id: uuid.UUID | None = None,
                 status: ReportStatus | None = None,
                 sort: str = Query("-created_at", max_length=100, description="`created_at`, `completed_at`, `status`; `-` for descending")):
    return _list(db, p, paging, sort, mission_id, status)


@router.get("/reports/{report_id}", response_model=Item[ReportOut], responses=errors(404), summary="Get a report")
def get_report(report_id: uuid.UUID, p: Principal = Depends(can_view), db: Session = Depends(get_db)):
    return Item(data=_out(jobs.get(db, p.organization_id, report_id)))


@router.get("/reports/{report_id}/download", response_class=StreamingResponse, summary="Download a report",
            responses={**errors(404, 409, 503), 200: {"description": "The file", "content": {"application/pdf": {}, "application/json": {}, "text/csv": {}}}})
def download_report(report_id: uuid.UUID, request: Request,
                    format: Literal["pdf", "json"] = Query("pdf", description="Ignored when `file` is given"),
                    file: str | None = Query(None, max_length=80, description="Exact name from `files`, for example one of the CSV tables"),
                    p: Principal = Depends(can_create), db: Session = Depends(get_db)):
    """Needs the role ANALYST or higher. Every download is recorded in the audit log."""
    r, name = jobs.get(db, p.organization_id, report_id), file or FORMATS[format]
    if r.status != "completed":
        raise PublicError(409, "REPORT_NOT_READY", f"The report is {r.status}")
    meta = (r.artifacts or {}).get(name)
    if meta is None:
        raise PublicError(404, "FILE_NOT_FOUND", "The report has no such file", {"files": sorted(r.artifacts or {})})
    try:
        store = get_storage()
        size, body = store.stat(meta["key"]), store.stream(meta["key"])
    except StorageError as exc:
        raise PublicError(503, "STORAGE_UNAVAILABLE", "The file store is unavailable") from exc
    AuditRepository(db).record(p.user.id, "file_accessed", "report", str(r.id), client_ip(request), {"artifact": name, "size": size, "via": "public_api"})
    return StreamingResponse(body, media_type=meta["content_type"], headers={
        "Content-Length": str(size), "Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})
