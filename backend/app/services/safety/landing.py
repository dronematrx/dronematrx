"""Safe landing site registry + recovery policy (Sprint 8.4)."""
from __future__ import annotations

import uuid

from geoalchemy2.shape import to_shape
from shapely.geometry import mapping
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.geo import geojson_to_geography, point_to_geojson
from app.models.audit_log import AuditLog
from app.models.drone import Drone
from app.models.geofence import Geofence
from app.models.sprint7_8 import SITE_AVAILABILITY, SITE_CLASSES, RecoveryPolicy, SafeLandingSite
from app.models.user import User
from app.services.safety.zones import Site, ZoneSet, nearest_feasible, usable_range_m

POLICY_FIELDS = ("geofence_action", "geofence_grace_s", "link_loss_timeout_s", "link_loss_action", "low_battery_pct", "battery_reserve_pct",
                 "low_battery_action")


class SafetyError(Exception):
    def __init__(self, code: str, message: str, status: int = 409):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


def site_view(s: SafeLandingSite, zones: ZoneSet | None = None) -> dict:
    v = {"id": str(s.id), "name": s.name, "latitude": s.latitude, "longitude": s.longitude, "altitude_m": s.altitude_m, "enabled": s.enabled,
         "availability": s.availability, "safety_class": s.safety_class, "notes": s.notes,
         "updated_at": s.updated_at.isoformat() if s.updated_at else None}
    if zones is not None:
        ok, why = zones.point_allowed(s.latitude, s.longitude)
        v["zone_ok"], v["zone_issue"] = ok, why
    return v


def org_zones(db: Session, org_id: uuid.UUID) -> ZoneSet:
    rows = db.execute(select(Geofence).where(Geofence.organization_id == org_id, Geofence.active.is_(True))).scalars().all()
    return ZoneSet.from_geojson([{"id": g.id, "name": g.name, "type": g.type, "geometry": mapping(to_shape(g.geometry)), "altitude_min": g.altitude_min,
                                  "altitude_max": g.altitude_max} for g in rows], get_settings().GEOFENCE_MAX_ALT_M)


def _audit(db: Session, user: User, action: str, rid: str, **meta) -> None:
    db.add(AuditLog(user_id=user.id, action=action, resource="safe_landing_site" if "site" in action else "recovery_policy", resource_id=rid,
                    event_metadata={"organization_id": str(user.organization_id), **meta}))


def _validate(data: dict) -> None:
    if "availability" in data and data["availability"] not in SITE_AVAILABILITY:
        raise SafetyError("BAD_AVAILABILITY", f"availability must be one of {', '.join(SITE_AVAILABILITY)}", 422)
    if "safety_class" in data and data["safety_class"] not in SITE_CLASSES:
        raise SafetyError("BAD_CLASS", f"safety_class must be one of {', '.join(SITE_CLASSES)}", 422)
    lat, lon = data.get("latitude"), data.get("longitude")
    if lat is not None and not -90 <= lat <= 90 or lon is not None and not -180 <= lon <= 180:
        raise SafetyError("BAD_COORDS", "Coordinates out of range", 422)


def list_sites(db: Session, org_id: uuid.UUID) -> list[dict]:
    z = org_zones(db, org_id)
    return [site_view(s, z) for s in db.execute(select(SafeLandingSite).where(SafeLandingSite.organization_id == org_id).order_by(SafeLandingSite.name)).scalars()]


def get_site(db: Session, org_id: uuid.UUID, site_id: uuid.UUID) -> SafeLandingSite:
    s = db.get(SafeLandingSite, site_id)
    if s is None or s.organization_id != org_id:
        raise SafetyError("SITE_NOT_FOUND", "Landing site not found", 404)
    return s


def create_site(db: Session, user: User, data: dict) -> dict:
    _validate(data)
    z = org_zones(db, user.organization_id)
    ok, why = z.point_allowed(data["latitude"], data["longitude"])
    if not ok:
        raise SafetyError("SITE_IN_RESTRICTED_ZONE", f"A landing site cannot be {why}", 409)
    s = SafeLandingSite(organization_id=user.organization_id, created_by=user.id, name=data["name"].strip(), latitude=data["latitude"],
                        longitude=data["longitude"], location=geojson_to_geography(point_to_geojson(data["longitude"], data["latitude"])),
                        altitude_m=data.get("altitude_m"), enabled=data.get("enabled", True), availability=data.get("availability", "available"),
                        safety_class=data.get("safety_class", "primary"), notes=data.get("notes"))
    db.add(s)
    db.flush()
    _audit(db, user, "landing_site_created", str(s.id), name=s.name, lat=s.latitude, lon=s.longitude)
    db.commit()
    db.refresh(s)
    return site_view(s, z)


def update_site(db: Session, user: User, site_id: uuid.UUID, data: dict) -> dict:
    s = get_site(db, user.organization_id, site_id)
    _validate(data)
    z = org_zones(db, user.organization_id)
    lat, lon = data.get("latitude", s.latitude), data.get("longitude", s.longitude)
    if "latitude" in data or "longitude" in data:
        ok, why = z.point_allowed(lat, lon)
        if not ok:
            raise SafetyError("SITE_IN_RESTRICTED_ZONE", f"A landing site cannot be {why}", 409)
        s.latitude, s.longitude = lat, lon
        s.location = geojson_to_geography(point_to_geojson(lon, lat))
    changed = {}
    for k in ("name", "altitude_m", "enabled", "availability", "safety_class", "notes"):
        if k in data and getattr(s, k) != data[k]:
            changed[k] = [getattr(s, k), data[k]]
            setattr(s, k, data[k])
    _audit(db, user, "landing_site_updated", str(s.id), changes={k: [str(a), str(b)] for k, (a, b) in changed.items()})
    db.commit()
    db.refresh(s)
    return site_view(s, z)


def delete_site(db: Session, user: User, site_id: uuid.UUID) -> None:
    s = get_site(db, user.organization_id, site_id)
    _audit(db, user, "landing_site_deleted", str(s.id), name=s.name)
    db.delete(s)
    db.commit()


def get_policy(db: Session, org_id: uuid.UUID) -> RecoveryPolicy:
    p = db.get(RecoveryPolicy, org_id)
    if p is None:
        p = RecoveryPolicy(organization_id=org_id, geofence_grace_s=get_settings().GEOFENCE_GRACE_S)
        db.add(p)
        db.commit()
        db.refresh(p)
    return p


def policy_view(p: RecoveryPolicy) -> dict:
    s = get_settings()
    return {**{k: getattr(p, k) for k in POLICY_FIELDS}, "updated_at": p.updated_at.isoformat() if p.updated_at else None,
            "auto_rth": {"simulation": s.GEOFENCE_AUTO_RTH_SIM, "hardware": s.GEOFENCE_AUTO_RTH_HARDWARE},
            "telemetry_max_age_s": s.GEOFENCE_TELEMETRY_MAX_AGE_S, "check_hz": s.GEOFENCE_CHECK_HZ, "max_alt_m": s.GEOFENCE_MAX_ALT_M}


def update_policy(db: Session, user: User, data: dict) -> dict:
    p = get_policy(db, user.organization_id)
    rules = {"geofence_action": ("rtl", "alert_only"), "link_loss_action": ("safe_site", "vehicle_failsafe"),
             "low_battery_action": ("safe_site", "rtl", "vehicle_failsafe")}
    for k, allowed in rules.items():
        if k in data and data[k] not in allowed:
            raise SafetyError("BAD_POLICY", f"{k} must be one of {', '.join(allowed)}", 422)
    bounds = {"geofence_grace_s": (0, 60), "link_loss_timeout_s": (2, 120), "low_battery_pct": (5, 80), "battery_reserve_pct": (0, 50)}
    for k, (lo, hi) in bounds.items():
        if k in data and not lo <= float(data[k]) <= hi:
            raise SafetyError("BAD_POLICY", f"{k} must be between {lo} and {hi}", 422)
    low = float(data.get("low_battery_pct", p.low_battery_pct))
    reserve = float(data.get("battery_reserve_pct", p.battery_reserve_pct))
    if reserve >= low:
        raise SafetyError("BAD_POLICY", "The battery reserve must be below the low-battery trigger", 422)
    old = {k: getattr(p, k) for k in POLICY_FIELDS}
    for k in POLICY_FIELDS:
        if k in data:
            setattr(p, k, data[k])
    p.updated_by = user.id
    _audit(db, user, "recovery_policy_updated", str(user.organization_id), old=old, new={k: getattr(p, k) for k in POLICY_FIELDS})
    db.commit()
    db.refresh(p)
    return policy_view(p)


def nearest(db: Session, org_id: uuid.UUID, lat: float, lon: float, battery: float | None = None, drone_id: uuid.UUID | None = None,
            allow_emergency: bool = True) -> dict:
    drone = None
    if drone_id is not None:
        drone = db.get(Drone, drone_id)
        if drone is None or drone.organization_id != org_id:
            raise SafetyError("DRONE_NOT_FOUND", "Drone not found", 404)
    pol = get_policy(db, org_id)
    sites = [Site(str(x.id), x.name, x.latitude, x.longitude, x.safety_class, x.availability, x.enabled)
             for x in db.execute(select(SafeLandingSite).where(SafeLandingSite.organization_id == org_id)).scalars()]
    cruise = (drone.max_speed * 0.7) if drone and drone.max_speed else None
    rng = usable_range_m(battery, pol.battery_reserve_pct, drone.endurance_minutes if drone else None, cruise)
    return nearest_feasible(lat, lon, sites, org_zones(db, org_id), rng, cruise, allow_emergency).to_dict()
