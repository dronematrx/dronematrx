"""Sprint 7: mission replay, reports, signed file access, clip/snapshot export.

All reads are organization-scoped (another organization's mission → 404).
Generating reports/exports and issuing links: ADMIN, OPERATOR, ANALYST.
"""
from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import RequireRole, require_any_authenticated
from app.db.session import SessionLocal, get_db
from app.models.audit_log import AuditLog
from app.models.sprint7_8 import MediaExport, MissionReport
from app.models.user import User
from app.services.exports import jobs as exportjobs
from app.services.replay import timeline
from app.services.reports import jobs as reportjobs
from app.services.reports import schema as reportschema
from app.services.storage import StorageError, get_storage
from app.services.storage import signing

router = APIRouter(prefix="/missions", tags=["replay"])
files_router = APIRouter(prefix="/files", tags=["files"])
require_report_write = RequireRole("ADMIN", "OPERATOR", "ANALYST")


def _ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def _err(exc) -> JSONResponse:
    return JSONResponse(status_code=exc.status, content={"detail": exc.message, "code": exc.code})


@router.get("/{mission_id}/replay")
def mission_replay(mission_id: uuid.UUID, max_points: int = Query(20000, ge=100, le=200000), video: bool = True,
                   db: Session = Depends(get_db), user: User = Depends(require_any_authenticated)):
    try:
        return timeline.build(db, user.organization_id, mission_id, max_points=max_points, include_video=video)
    except timeline.ReplayError as exc:
        return _err(exc)


# ---------------------------------------------------------------- reports

class ReportIn(BaseModel):
    sections: list[str] | None = None


@router.get("/reports/schema")
def report_schema(user: User = Depends(require_any_authenticated)) -> dict:
    return reportschema.json_schema()


@router.post("/{mission_id}/reports", status_code=202)
def create_report(mission_id: uuid.UUID, payload: ReportIn, db: Session = Depends(get_db), user: User = Depends(require_report_write)):
    try:
        r = reportjobs.request_report(db, user, mission_id, payload.sections)
    except (timeline.ReplayError, reportjobs.ReportError) as exc:
        return _err(exc)
    reportjobs.start(SessionLocal, r.id)
    return reportjobs.view(r)


@router.get("/{mission_id}/reports")
def list_reports(mission_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(require_any_authenticated)):
    try:
        timeline.get_mission(db, user.organization_id, mission_id)
    except timeline.ReplayError as exc:
        return _err(exc)
    rows = db.query(MissionReport).filter(MissionReport.mission_id == mission_id, MissionReport.organization_id == user.organization_id) \
        .order_by(MissionReport.created_at.desc()).limit(50).all()
    return [reportjobs.view(r) for r in rows]


@router.get("/reports/{report_id}")
def get_report(report_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(require_any_authenticated)):
    try:
        return reportjobs.view(reportjobs.get(db, user.organization_id, report_id))
    except reportjobs.ReportError as exc:
        return _err(exc)


class LinkIn(BaseModel):
    artifact: str = Field(..., max_length=80)


@router.post("/reports/{report_id}/links")
def report_link(report_id: uuid.UUID, payload: LinkIn, request: Request, db: Session = Depends(get_db),
                user: User = Depends(require_report_write)):
    try:
        r = reportjobs.get(db, user.organization_id, report_id)
    except reportjobs.ReportError as exc:
        return _err(exc)
    if r.status != "completed" or payload.artifact not in (r.artifacts or {}):
        return JSONResponse(status_code=409, content={"detail": "That file is not available for this report", "code": "ARTIFACT_UNAVAILABLE"})
    token, exp = signing.sign("report", str(r.id), payload.artifact, str(r.organization_id), str(user.id))
    db.add(AuditLog(user_id=user.id, action="file_link_issued", resource="mission_report", resource_id=str(r.id), ip_address=_ip(request),
                    event_metadata={"organization_id": str(r.organization_id), "artifact": payload.artifact, "expires_at": exp}))
    db.commit()
    return {"url": signing.link_url(token), "expires_at": exp, "artifact": payload.artifact}


# ---------------------------------------------------------------- clip / snapshot export

class ExportIn(BaseModel):
    kind: Literal["clip", "snapshot"]
    t: float = Field(..., ge=0, description="seconds since the replay t0")
    duration_s: float | None = Field(None, gt=0)
    feed_id: str
    pip_feed_id: str | None = None
    pip_position: Literal["top-right", "top-left", "bottom-right", "bottom-left"] = "top-right"


@router.post("/{mission_id}/exports", status_code=202)
def create_export(mission_id: uuid.UUID, payload: ExportIn, db: Session = Depends(get_db), user: User = Depends(require_report_write)):
    try:
        e = exportjobs.request_export(db, user, mission_id, payload.kind, payload.t, payload.duration_s, payload.feed_id,
                                      payload.pip_feed_id, payload.pip_position)
    except (timeline.ReplayError, exportjobs.ExportError) as exc:
        return _err(exc)
    exportjobs.start(SessionLocal, e.id)
    return exportjobs.view(e)


@router.get("/{mission_id}/exports")
def list_exports(mission_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(require_any_authenticated)):
    try:
        timeline.get_mission(db, user.organization_id, mission_id)
    except timeline.ReplayError as exc:
        return _err(exc)
    rows = db.query(MediaExport).filter(MediaExport.mission_id == mission_id, MediaExport.organization_id == user.organization_id) \
        .order_by(MediaExport.created_at.desc()).limit(50).all()
    return [exportjobs.view(e) for e in rows]


@router.get("/exports/{export_id}")
def get_export(export_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(require_any_authenticated)):
    try:
        return exportjobs.view(exportjobs.get(db, user.organization_id, export_id))
    except exportjobs.ExportError as exc:
        return _err(exc)


@router.post("/exports/{export_id}/cancel")
def cancel_export(export_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(require_report_write)):
    try:
        e = exportjobs.cancel(db, user.organization_id, export_id)
    except exportjobs.ExportError as exc:
        return _err(exc)
    db.add(AuditLog(user_id=user.id, action="export_cancel_requested", resource="media_export", resource_id=str(e.id),
                    event_metadata={"organization_id": str(user.organization_id)}))
    db.commit()
    return exportjobs.view(e)


@router.post("/exports/{export_id}/link")
def export_link(export_id: uuid.UUID, request: Request, db: Session = Depends(get_db), user: User = Depends(require_report_write)):
    try:
        e = exportjobs.get(db, user.organization_id, export_id)
    except exportjobs.ExportError as exc:
        return _err(exc)
    if e.status != "completed" or not e.storage_key:
        return JSONResponse(status_code=409, content={"detail": "The export is not finished", "code": "ARTIFACT_UNAVAILABLE"})
    name = e.storage_key.rsplit("/", 1)[-1]
    token, exp = signing.sign("export", str(e.id), name, str(e.organization_id), str(user.id))
    db.add(AuditLog(user_id=user.id, action="file_link_issued", resource="media_export", resource_id=str(e.id), ip_address=_ip(request),
                    event_metadata={"organization_id": str(e.organization_id), "artifact": name, "expires_at": exp}))
    db.commit()
    return {"url": signing.link_url(token), "expires_at": exp, "artifact": name}


# ---------------------------------------------------------------- signed file access

def _deny(db: Session, request: Request, reason: str, claims: signing.LinkClaims | None = None, status: int = 403) -> JSONResponse:
    db.add(AuditLog(user_id=uuid.UUID(claims.issued_by) if claims else None, action="file_access_denied", resource="file",
                    resource_id=claims.resource_id if claims else None, ip_address=_ip(request),
                    event_metadata={"reason": reason, "organization_id": claims.organization_id if claims else None,
                                    "artifact": claims.artifact if claims else None, "user_agent": request.headers.get("user-agent", "")[:200]}))
    db.commit()
    msg = {"expired": "This download link has expired", "bad_signature": "Invalid download link", "malformed": "Invalid download link"}
    return JSONResponse(status_code=status, content={"detail": msg.get(reason, "Access denied"), "code": f"LINK_{reason.upper()}"})


@files_router.get("/{token}")
def download(token: str, request: Request, db: Session = Depends(get_db)):
    try:
        claims = signing.verify(token)
    except signing.LinkError as exc:
        return _deny(db, request, exc.reason, exc.claims)
    rid = uuid.UUID(claims.resource_id)
    if claims.kind == "report":
        row = db.get(MissionReport, rid)
        meta = (row.artifacts or {}).get(claims.artifact) if row else None
        key, ctype, filename = (meta or {}).get("key"), (meta or {}).get("content_type"), claims.artifact
    elif claims.kind == "export":
        row = db.get(MediaExport, rid)
        key = row.storage_key if row else None
        ctype = "video/mp4" if row is not None and row.kind == "clip" else "image/png"
        filename = key.rsplit("/", 1)[-1] if key else None
    else:
        return _deny(db, request, "malformed", claims)
    if row is None or str(row.organization_id) != claims.organization_id or not key:
        return _deny(db, request, "not_found_or_wrong_org", claims, 404)
    store = get_storage()
    try:
        size = store.stat(key)
        body = store.stream(key)
    except StorageError:
        return _deny(db, request, "object_missing", claims, 404)
    db.add(AuditLog(user_id=uuid.UUID(claims.issued_by), action="file_accessed", resource=claims.kind, resource_id=claims.resource_id,
                    ip_address=_ip(request), event_metadata={"organization_id": claims.organization_id, "artifact": filename, "size": size,
                                                             "link_issued_at": claims.issued_at, "user_agent": request.headers.get("user-agent", "")[:200]}))
    db.commit()
    return StreamingResponse(body, media_type=ctype, headers={"Content-Length": str(size), "Cache-Control": "no-store",
                                                              "Content-Disposition": f'attachment; filename="{filename}"',
                                                              "X-Content-Type-Options": "nosniff"})


@router.get("/storage/health")
def storage_health(user: User = Depends(require_any_authenticated)) -> dict:
    return get_storage().health()


__all__ = ["router", "files_router"]
