"""Analytics dashboard API (Sprint 9.1). Every chart: JSON, or CSV with ?format=csv."""
from __future__ import annotations

from datetime import datetime
from typing import Callable

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.api.deps import RequirePermission
from app.core.permissions import has_permission
from app.db.session import get_db
from app.models.organization import Organization
from app.models.user import User
from app.repositories.audit_repository import AuditRepository
from app.services import analytics as an

router = APIRouter(prefix="/analytics", tags=["analytics"])
can_view = RequirePermission("analytics.view")

CHARTS: dict[str, Callable] = {"kpis": an.kpis, "coverage": an.coverage, "detections": an.detections,
                               "battery": an.battery, "timeline": an.timeline}


def _serve(chart: str, request: Request, db: Session, user: User, start: datetime | None, end: datetime | None,
           bucket: str | None, source: str | None, fmt: str):
    org = db.get(Organization, user.organization_id)
    try:
        r = an.make_range(start, end, bucket, org.timezone or "UTC", source, db)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    data = CHARTS[chart](db, user.organization_id, r)
    if fmt == "json":
        return data
    if not has_permission(user.role, "analytics.export"):
        AuditRepository(db).record(user.id, "analytics_export_denied", "analytics", chart, request.client.host if request.client else None,
                                   {"chart": chart}, outcome="denied")
        raise HTTPException(403, f"Role '{user.role}' lacks permission 'analytics.export'")
    body = an.to_csv(chart, data)
    AuditRepository(db).record(user.id, "analytics_exported", "analytics", chart, request.client.host if request.client else None,
                               {"chart": chart, **data["range"]})
    name = f"dronematrx_{chart}_{r.start:%Y%m%d}-{r.end:%Y%m%d}.csv"
    return Response(body, media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{name}"'})


def _make(chart: str):
    def endpoint(request: Request, start: datetime | None = None, end: datetime | None = None, bucket: str | None = None,
                 source: str | None = None, format: str = Query("json", pattern="^(json|csv)$"),  # noqa: A002
                 db: Session = Depends(get_db), user: User = Depends(can_view)):
        return _serve(chart, request, db, user, start, end, bucket, source, format)
    endpoint.__name__ = f"analytics_{chart}"
    return endpoint


for _chart in CHARTS:
    router.add_api_route(f"/{_chart}", _make(_chart), methods=["GET"], name=f"analytics_{_chart}")
