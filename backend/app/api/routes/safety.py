"""Sprint 8.3 / 8.4: safety monitor status, safe landing sites, recovery policy.

view = any role; sites = ADMIN, OPERATOR; policy = ADMIN."""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import RequireRole, require_admin, require_any_authenticated
from app.db.session import get_db
from app.models.sprint7_8 import FlightEvent
from app.models.user import User
from app.services import flight_events
from app.services.safety import landing

router = APIRouter(prefix="/safety", tags=["safety"])
require_site_write = RequireRole("ADMIN", "OPERATOR")


def _err(exc: landing.SafetyError) -> JSONResponse:
    return JSONResponse(status_code=exc.status, content={"detail": exc.message, "code": exc.code})


def _invalidate(request: Request) -> None:
    svc = getattr(request.app.state, "safety", None)
    if svc is not None:
        svc.invalidate()


class SiteIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    latitude: float = Field(..., ge=-90, le=90)
    longitude: float = Field(..., ge=-180, le=180)
    altitude_m: float | None = Field(None, ge=-500, le=9000)
    enabled: bool = True
    availability: str = "available"
    safety_class: str = "primary"
    notes: str | None = Field(None, max_length=1000)


class SitePatch(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=120)
    latitude: float | None = Field(None, ge=-90, le=90)
    longitude: float | None = Field(None, ge=-180, le=180)
    altitude_m: float | None = Field(None, ge=-500, le=9000)
    enabled: bool | None = None
    availability: str | None = None
    safety_class: str | None = None
    notes: str | None = Field(None, max_length=1000)


@router.get("/landing-sites")
def list_sites(db: Session = Depends(get_db), user: User = Depends(require_any_authenticated)):
    return landing.list_sites(db, user.organization_id)


@router.post("/landing-sites", status_code=201)
def create_site(payload: SiteIn, request: Request, db: Session = Depends(get_db), user: User = Depends(require_site_write)):
    try:
        v = landing.create_site(db, user, payload.model_dump())
    except landing.SafetyError as exc:
        return _err(exc)
    _invalidate(request)
    return v


@router.patch("/landing-sites/{site_id}")
def update_site(site_id: uuid.UUID, payload: SitePatch, request: Request, db: Session = Depends(get_db), user: User = Depends(require_site_write)):
    try:
        v = landing.update_site(db, user, site_id, payload.model_dump(exclude_unset=True))
    except landing.SafetyError as exc:
        return _err(exc)
    _invalidate(request)
    return v


@router.delete("/landing-sites/{site_id}", status_code=204)
def delete_site(site_id: uuid.UUID, request: Request, db: Session = Depends(get_db), user: User = Depends(require_site_write)):
    try:
        landing.delete_site(db, user, site_id)
    except landing.SafetyError as exc:
        return _err(exc)
    _invalidate(request)
    return None


@router.get("/landing-sites/nearest")
def nearest_site(lat: float = Query(..., ge=-90, le=90), lon: float = Query(..., ge=-180, le=180), battery: float | None = Query(None, ge=0, le=100),
                 drone_id: uuid.UUID | None = None, allow_emergency: bool = True, db: Session = Depends(get_db),
                 user: User = Depends(require_any_authenticated)):
    try:
        return landing.nearest(db, user.organization_id, lat, lon, battery, drone_id, allow_emergency)
    except landing.SafetyError as exc:
        return _err(exc)


class PolicyIn(BaseModel):
    geofence_action: str | None = None
    geofence_grace_s: float | None = None
    link_loss_timeout_s: float | None = None
    link_loss_action: str | None = None
    low_battery_pct: float | None = None
    battery_reserve_pct: float | None = None
    low_battery_action: str | None = None


@router.get("/policy")
def get_policy(db: Session = Depends(get_db), user: User = Depends(require_any_authenticated)):
    return landing.policy_view(landing.get_policy(db, user.organization_id))


@router.put("/policy")
def put_policy(payload: PolicyIn, request: Request, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    try:
        v = landing.update_policy(db, user, payload.model_dump(exclude_none=True))
    except landing.SafetyError as exc:
        return _err(exc)
    _invalidate(request)
    return v


@router.get("/events")
def safety_events(limit: int = Query(50, ge=1, le=500), drone_id: uuid.UUID | None = None, db: Session = Depends(get_db),
                  user: User = Depends(require_any_authenticated)):
    q = select(FlightEvent).where(FlightEvent.organization_id == user.organization_id)
    if drone_id:
        q = q.where(FlightEvent.drone_id == drone_id)
    return [flight_events.view(e) for e in db.execute(q.order_by(FlightEvent.occurred_at.desc()).limit(limit)).scalars()]


@router.get("/monitor")
def monitor_status(request: Request, user: User = Depends(require_any_authenticated)) -> dict:
    svc = getattr(request.app.state, "safety", None)
    if svc is None:
        return {"running": False}
    org = str(user.organization_id)
    drones = {k: {"fence": v.fence, "battery_state": v.battery_state, "link_lost": v.link_lost, "stale": v.stale_flagged, "attempts": v.attempts}
              for k, v in svc.monitor.state.items() if v.org == org}  # never another organization's drones
    return {"running": True, "hz": round(1 / svc.period, 2), "last_tick": svc.last_tick, "drones": drones}
