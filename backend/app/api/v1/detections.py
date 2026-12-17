"""Public detection endpoints (read only)."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import select
from sqlalchemy.orm import Session, defer

from app.api.v1.deps import Principal, Require
from app.api.v1.errors import PublicError
from app.api.v1.schemas import DetectionDetailOut, DetectionOut, Item, Page, Paging, check_range, errors, order_by, paginate, to_utc
from app.db.session import get_db
from app.models.drone import Drone
from app.models.mission_control import Detection
from app.services.mission_control import detections as detsvc

router = APIRouter(prefix="/detections", tags=["Detections"])
can_view = Require("missions.view")
SORT = {"detected_at": Detection.inferred_at, "confidence": Detection.confidence, "type": Detection.label}


def _query():
    # Image bytes have their own endpoint: never load them for a list.
    return (select(Detection, Drone.name, Detection.thumbnail.is_not(None).label("has_media")).options(defer(Detection.thumbnail))
            .outerjoin(Drone, Drone.id == Detection.drone_id))


def _out(d: Detection, drone_name: str | None, has_media: bool) -> dict:
    return {"id": d.id, "mission_id": d.mission_id, "drone_id": d.drone_id, "drone_name": drone_name, "type": d.label, "confidence": d.confidence,
            "provider": d.provider, "test_fixture": d.provider == "test_fixture", "latitude": d.latitude, "longitude": d.longitude,
            "detected_at": d.inferred_at, "received_at": d.received_at, "review_status": d.review_status,
            "media": [{"kind": "thumbnail", "path": f"/detections/{d.id}/media"}] if has_media else []}


@router.get("", response_model=Page[DetectionOut], responses=errors(), summary="List detections")
def list_detections(
    paging: Paging = Depends(), p: Principal = Depends(can_view), db: Session = Depends(get_db),
    mission_id: uuid.UUID | None = None, drone_id: uuid.UUID | None = None,
    type: str | None = Query(None, min_length=1, max_length=40, description="Label, for example `person`"),
    review_status: Literal["pending", "accepted", "rejected"] | None = None,
    min_confidence: float | None = Query(None, ge=0, le=1),
    detected_after: datetime | None = None, detected_before: datetime | None = None,
    sort: str = Query("-detected_at", max_length=100, description="`detected_at`, `confidence`, `type`; `-` for descending"),
):
    check_range(detected_after, detected_before, ("detected_after", "detected_before"))
    stmt = _query().where(Detection.organization_id == p.organization_id)
    for column, value in ((Detection.mission_id, mission_id), (Detection.drone_id, drone_id), (Detection.label, type), (Detection.review_status, review_status)):
        if value is not None:
            stmt = stmt.where(column == value)
    if min_confidence is not None:
        stmt = stmt.where(Detection.confidence >= min_confidence)
    if detected_after:
        stmt = stmt.where(Detection.inferred_at >= to_utc(detected_after))
    if detected_before:
        stmt = stmt.where(Detection.inferred_at < to_utc(detected_before))
    rows, total = paginate(db, stmt.order_by(*order_by(sort, SORT, Detection.id)), paging)
    return Page(data=[DetectionOut(**_out(*r)) for r in rows], pagination=paging.meta(total))


@router.get("/{detection_id}", response_model=Item[DetectionDetailOut], responses=errors(404), summary="Get a detection")
def get_detection(detection_id: uuid.UUID, p: Principal = Depends(can_view), db: Session = Depends(get_db)):
    r = db.execute(_query().where(Detection.id == detection_id, Detection.organization_id == p.organization_id)).one_or_none()
    if r is None:
        raise PublicError(404, "DETECTION_NOT_FOUND", "Detection not found")
    d = r[0]
    return Item(data=DetectionDetailOut(**_out(*r), bounding_box=d.bbox or {}, location_error=d.location_error, reviewed_at=d.reviewed_at,
                                        reject_reason=d.reject_reason))


@router.get("/{detection_id}/media", response_class=Response, summary="Download a detection's image",
            responses={**errors(404), 200: {"description": "The image", "content": {"image/png": {}, "image/jpeg": {}}}})
def detection_media(detection_id: uuid.UUID, p: Principal = Depends(can_view), db: Session = Depends(get_db)):
    data, media_type = detsvc.thumbnail(db, p.organization_id, detection_id)
    return Response(data, media_type=media_type, headers={"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"})
