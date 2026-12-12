"""Sprint 8.2 Model Management (Settings → Plugins → Model Management).

view = any role; upload / validate / approve / deploy / disable / delete = ADMIN;
confidence threshold = ADMIN, OPERATOR. Companion download = ADMIN, OPERATOR.
"""
from __future__ import annotations

import json
import uuid

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import RequireRole, require_admin, require_any_authenticated
from app.db.session import get_db
from app.models.audit_log import AuditLog
from app.models.user import User
from app.services import model_mgmt as mm

router = APIRouter(prefix="/models", tags=["models"])
require_tuner = RequireRole("ADMIN", "OPERATOR")


def _err(exc: mm.ModelError) -> JSONResponse:
    return JSONResponse(status_code=exc.status, content={"detail": exc.message, "code": exc.code})


@router.get("")
def list_models(db: Session = Depends(get_db), user: User = Depends(require_any_authenticated)):
    return [mm.view(m) for m in mm.listing(db, user.organization_id)]


@router.get("/runtime")
def runtime(user: User = Depends(require_any_authenticated)) -> dict:
    return mm.runtime_info()


@router.post("", status_code=201)
def upload_model(file: UploadFile = File(...), name: str = Form(...), task: str | None = Form(None), labels: str | None = Form(None),
                 confidence_threshold: float = Form(0.35), db: Session = Depends(get_db), user: User = Depends(require_admin)):
    if task not in (None, "", "detection", "classification"):
        return JSONResponse(status_code=422, content={"detail": "task must be detection or classification", "code": "BAD_TASK"})
    parsed: list[str] | None = None
    if labels:
        try:
            parsed = json.loads(labels) if labels.strip().startswith("[") else [x.strip() for x in labels.split(",") if x.strip()]
        except json.JSONDecodeError:
            return JSONResponse(status_code=422, content={"detail": "labels must be a JSON list or comma-separated", "code": "BAD_LABELS"})
        if not isinstance(parsed, list) or not all(isinstance(x, str) and 0 < len(x) <= 60 for x in parsed) or len(parsed) > 1000:
            return JSONResponse(status_code=422, content={"detail": "labels must be up to 1000 short strings", "code": "BAD_LABELS"})
    try:
        m = mm.upload(db, user, file.filename or "", file.file, name, task or None, parsed, confidence_threshold)
    except mm.ModelError as exc:
        return _err(exc)
    return mm.view(m)


@router.get("/{model_id}")
def get_model(model_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(require_any_authenticated)):
    try:
        return mm.view(mm.get(db, user.organization_id, model_id))
    except mm.ModelError as exc:
        return _err(exc)


class ThresholdIn(BaseModel):
    confidence_threshold: float = Field(..., gt=0, lt=1)


@router.patch("/{model_id}")
def update_model(model_id: uuid.UUID, payload: ThresholdIn, db: Session = Depends(get_db), user: User = Depends(require_tuner)):
    try:
        return mm.view(mm.set_threshold(db, user, mm.get(db, user.organization_id, model_id), payload.confidence_threshold))
    except mm.ModelError as exc:
        return _err(exc)


@router.post("/{model_id}/validate")
def validate_model(model_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    try:
        return mm.view(mm.simulate(db, user, mm.get(db, user.organization_id, model_id)))
    except mm.ModelError as exc:
        return _err(exc)


@router.post("/{model_id}/approve")
def approve_model(model_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    try:
        return mm.view(mm.approve(db, user, mm.get(db, user.organization_id, model_id)))
    except mm.ModelError as exc:
        return _err(exc)


class DeployIn(BaseModel):
    drone_ids: list[uuid.UUID] = Field(..., min_length=1, max_length=200)
    allow_hardware: bool = False


@router.post("/{model_id}/deploy")
def deploy_model(model_id: uuid.UUID, payload: DeployIn, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    try:
        return mm.view(mm.deploy(db, user, mm.get(db, user.organization_id, model_id), payload.drone_ids, payload.allow_hardware))
    except mm.ModelError as exc:
        return _err(exc)


@router.post("/{model_id}/disable")
def disable_model(model_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    try:
        return mm.view(mm.disable(db, user, mm.get(db, user.organization_id, model_id)))
    except mm.ModelError as exc:
        return _err(exc)


@router.post("/{model_id}/enable")
def enable_model(model_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    try:
        return mm.view(mm.enable(db, user, mm.get(db, user.organization_id, model_id)))
    except mm.ModelError as exc:
        return _err(exc)


@router.delete("/{model_id}", status_code=204)
def delete_model(model_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    try:
        mm.delete(db, user, mm.get(db, user.organization_id, model_id))
    except mm.ModelError as exc:
        return _err(exc)
    return None


@router.get("/{model_id}/file")
def download_model(model_id: uuid.UUID, request: Request, db: Session = Depends(get_db), user: User = Depends(require_tuner)):
    """For the companion computer: only deployable models, verified by sha256 on the other side."""
    try:
        m = mm.get(db, user.organization_id, model_id)
    except mm.ModelError as exc:
        return _err(exc)
    if m.status not in ("ready_for_deployment", "deployed"):
        return JSONResponse(status_code=409, content={"detail": "Only approved models can be downloaded", "code": "NOT_APPROVED"})
    db.add(AuditLog(user_id=user.id, action="model_downloaded", resource="ml_model", resource_id=str(m.id),
                    ip_address=request.client.host if request.client else None,
                    event_metadata={"organization_id": str(m.organization_id), "sha256": m.sha256}))
    db.commit()
    return FileResponse(mm.abs_path(m), media_type="application/octet-stream", filename=f"{m.name}-v{m.version}.onnx",
                        headers={"X-Model-SHA256": m.sha256, "Cache-Control": "no-store"})
