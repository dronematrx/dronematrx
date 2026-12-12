"""In-memory geofence evaluation and safe-landing-site selection (pure, fast).

Geometry is evaluated with shapely on prepared polygons in lon/lat (point in
polygon is projection-independent); distances use haversine. One check of a
drone against an organization's zones is microseconds, so the 1 Hz monitor
never needs a database round trip per drone.

Zone semantics
    nfz         forbidden at every altitude
    exclusion   forbidden between altitude_min and altitude_max
    inclusion   the drone must be inside at least one (if any exist) and
                below that zone's altitude_max (the altitude ceiling)
    ceiling     GEOFENCE_MAX_ALT_M applies everywhere (regulatory limit)
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import shapely
from shapely.geometry import LineString, Point, shape
from shapely.prepared import prep

EARTH_R = 6_371_000.0
CLASS_RANK = {"primary": 0, "secondary": 1, "emergency_only": 2}


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_R * math.asin(min(1.0, math.sqrt(a)))


@dataclass
class Zone:
    id: str
    name: str
    type: str  # inclusion | exclusion | nfz
    geometry: object
    alt_min: float | None
    alt_max: float | None
    prepared: object = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self.prepared = prep(self.geometry)
        shapely.prepare(self.geometry)  # also speeds up the vectorised checks below


@dataclass
class Violation:
    kind: str  # nfz | exclusion | outside_inclusion | altitude_ceiling
    zone_id: str | None
    zone_name: str | None
    detail: str

    def to_dict(self) -> dict:
        return {"kind": self.kind, "zone_id": self.zone_id, "zone_name": self.zone_name, "detail": self.detail}


class ZoneSet:
    def __init__(self, zones: list[Zone], max_alt_m: float = 120.0):
        self.zones = zones
        self.max_alt_m = max_alt_m
        self.forbidden = [z for z in zones if z.type in ("nfz", "exclusion")]
        self.inclusion = [z for z in zones if z.type == "inclusion"]

    @classmethod
    def from_geojson(cls, rows: list[dict], max_alt_m: float = 120.0) -> "ZoneSet":
        """rows: {id, name, type, geometry (GeoJSON), altitude_min, altitude_max}"""
        return cls([Zone(str(r["id"]), r["name"], r["type"], shape(r["geometry"]), r.get("altitude_min"), r.get("altitude_max")) for r in rows], max_alt_m)

    def evaluate(self, lat: float, lon: float, alt: float | None) -> list[Violation]:
        pt = Point(lon, lat)
        out: list[Violation] = []
        a = alt if alt is not None else 0.0
        for z in self.forbidden:
            if not z.prepared.covers(pt):
                continue
            if z.type == "nfz":
                out.append(Violation("nfz", z.id, z.name, f"inside no-fly zone {z.name}"))
            elif (z.alt_min is None or a >= z.alt_min) and (z.alt_max is None or a <= z.alt_max):
                out.append(Violation("exclusion", z.id, z.name, f"inside exclusion zone {z.name} at {a:.0f} m"))
        ceiling = self.max_alt_m
        if self.inclusion:
            inside = [z for z in self.inclusion if z.prepared.covers(pt)]
            if not inside:
                out.append(Violation("outside_inclusion", None, None, "outside every inclusion geofence"))
            else:
                caps = [z.alt_max for z in inside if z.alt_max is not None]
                if caps:
                    ceiling = min(ceiling, max(caps))  # the most permissive zone the drone is inside
        if alt is not None and alt > ceiling + 0.5:  # 0.5 m tolerance against baro noise
            out.append(Violation("altitude_ceiling", None, None, f"altitude {alt:.1f} m above the {ceiling:.0f} m ceiling"))
        return out

    def point_allowed(self, lat: float, lon: float) -> tuple[bool, str | None]:
        pt = Point(lon, lat)
        for z in self.forbidden:
            if z.prepared.covers(pt):
                return False, f"inside {z.type} {z.name}"
        if self.inclusion and not any(z.prepared.covers(pt) for z in self.inclusion):
            return False, "outside the inclusion geofence"
        return True, None

    def path_crosses(self, lat1: float, lon1: float, lat2: float, lon2: float) -> str | None:
        if (lat1, lon1) == (lat2, lon2):
            return None
        line = LineString([(lon1, lat1), (lon2, lat2)])
        for z in self.forbidden:
            if z.type == "nfz" and z.prepared.intersects(line):
                return z.name
        return None

    def points_allowed(self, lats: list[float], lons: list[float]) -> list[str | None]:
        """Vectorised point_allowed: None where allowed, else the same reason text."""
        pts = shapely.points(np.asarray(lons, float), np.asarray(lats, float))
        out: list[str | None] = [None] * len(pts)
        open_ = np.ones(len(pts), bool)
        for z in self.forbidden:  # same zone order as point_allowed -> same first reason
            hit = open_ & shapely.covers(z.geometry, pts)
            for i in np.flatnonzero(hit):
                out[i] = f"inside {z.type} {z.name}"
            open_ &= ~hit
        if self.inclusion and open_.any():
            inside = np.zeros(len(pts), bool)
            for z in self.inclusion:
                inside |= shapely.covers(z.geometry, pts)
            for i in np.flatnonzero(open_ & ~inside):
                out[i] = "outside the inclusion geofence"
        return out

    def paths_cross(self, lat1: float, lon1: float, lats2: list[float], lons2: list[float]) -> list[str | None]:
        """Vectorised path_crosses from one start to many ends."""
        n = len(lats2)
        out: list[str | None] = [None] * n
        lat2, lon2 = np.asarray(lats2, float), np.asarray(lons2, float)
        open_ = ~((lat2 == lat1) & (lon2 == lon1))
        if not open_.any():
            return out
        coords = np.empty((n, 2, 2))
        coords[:, 0, 0], coords[:, 0, 1] = lon1, lat1
        coords[:, 1, 0], coords[:, 1, 1] = lon2, lat2
        lines = shapely.linestrings(coords)
        for z in self.forbidden:
            if z.type != "nfz":
                continue
            hit = open_ & shapely.intersects(z.geometry, lines)
            for i in np.flatnonzero(hit):
                out[i] = z.name
            open_ &= ~hit
        return out


@dataclass
class Site:
    id: str
    name: str
    lat: float
    lon: float
    safety_class: str
    availability: str = "available"
    enabled: bool = True


@dataclass
class SiteChoice:
    site: Site | None
    distance_m: float | None
    eta_s: float | None
    range_m: float | None
    rejected: list[dict]
    reason: str  # why this site / why none
    elapsed_ms: float = 0.0

    def to_dict(self) -> dict:
        s = self.site
        return {"site": None if s is None else {"id": s.id, "name": s.name, "latitude": s.lat, "longitude": s.lon, "safety_class": s.safety_class},
                "distance_m": None if self.distance_m is None else round(self.distance_m, 1), "eta_s": None if self.eta_s is None else round(self.eta_s, 1),
                "range_m": None if self.range_m is None else round(self.range_m, 1), "rejected": self.rejected[:50], "reason": self.reason,
                "elapsed_ms": round(self.elapsed_ms, 3)}


def usable_range_m(battery_pct: float | None, reserve_pct: float, endurance_min: float | None, cruise_mps: float | None) -> float | None:
    """Distance the drone can fly before dipping into its reserve. None = unknown (not assumed infinite by callers)."""
    if battery_pct is None or not endurance_min or not cruise_mps:
        return None
    usable = max(0.0, battery_pct - reserve_pct) / 100.0
    return usable * endurance_min * 60.0 * cruise_mps


def nearest_feasible(lat: float, lon: float, sites: list[Site], zones: ZoneSet | None, range_m: float | None, cruise_mps: float | None,
                     allow_emergency: bool = True) -> SiteChoice:
    """Nearest enabled, available site that is legal to land on, reachable on a path
    that crosses no NFZ, within usable battery range. emergency_only sites are used
    only when no primary/secondary site is feasible."""
    import time

    t = time.perf_counter()
    rejected: list[dict] = []
    candidates: list[tuple[float, Site]] = []
    for s in sites:  # cheap filters first, for every site
        if not s.enabled:
            rejected.append({"id": s.id, "name": s.name, "reason": "disabled"})
            continue
        if s.availability != "available":
            rejected.append({"id": s.id, "name": s.name, "reason": s.availability})
            continue
        d = haversine_m(lat, lon, s.lat, s.lon)
        if range_m is not None and d > range_m:
            rejected.append({"id": s.id, "name": s.name, "reason": f"out of range ({d:.0f} m > {range_m:.0f} m usable)"})
            continue
        candidates.append((d, s))
    candidates.sort(key=lambda x: (x[0], CLASS_RANK.get(x[1].safety_class, 3)))
    chosen: tuple[float, Site] | None = None
    emergency: tuple[float, Site] | None = None
    # Geometry checks nearest first, in vectorised chunks, stopping at the first feasible
    # normal site. Chunking keeps the usual case (a near site is feasible) cheap and the
    # worst case (e.g. the drone is inside a no-fly zone, so every path crosses it) fast.
    chunk = 64
    for c0 in range(0, len(candidates), chunk):
        part = candidates[c0:c0 + chunk]
        if zones is not None:
            lats, lons = [s.lat for _, s in part], [s.lon for _, s in part]
            point_why = zones.points_allowed(lats, lons)
            crossed = zones.paths_cross(lat, lon, lats, lons)
        else:
            point_why = crossed = [None] * len(part)
        for (d, s), why, cross in zip(part, point_why, crossed):
            if s.safety_class == "emergency_only" and emergency is not None:
                continue
            if why:
                rejected.append({"id": s.id, "name": s.name, "reason": why})
                continue
            if cross:
                rejected.append({"id": s.id, "name": s.name, "reason": f"direct path crosses no-fly zone {cross}"})
                continue
            if s.safety_class == "emergency_only":
                emergency = (d, s)
                continue
            chosen = (d, s)
            break
        if chosen is not None:
            break
    normal = chosen is not None
    pick = chosen or (emergency if allow_emergency else None)
    if pick is None:
        reason = "no feasible safe landing site" + (" (emergency-only sites excluded)" if emergency and not allow_emergency else "")
        return SiteChoice(None, None, None, range_m, rejected, reason, (time.perf_counter() - t) * 1000)
    d, s = pick
    reason = "nearest feasible site" + ("" if normal else " (emergency-only: no primary/secondary site feasible)") + \
             ("" if range_m is not None else "; battery range unknown, not range-checked")
    return SiteChoice(s, d, d / cruise_mps if cruise_mps else None, range_m, rejected, reason, (time.perf_counter() - t) * 1000)
