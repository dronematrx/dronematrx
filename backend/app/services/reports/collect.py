"""Turn the replay dataset into the report document (schema.MissionReportData).

Nothing is invented: a value that cannot be derived from recorded data is
null and the reason is added to `missing`.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any

from shapely.geometry import LineString, Polygon, shape
from shapely.ops import unary_union

from app.services.coordination.task_generation import swath_width
from app.services.replay.sync import GAP_S
from app.services.reports.schema import SECTIONS

R_EARTH = 6371008.8


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R_EARTH * math.asin(math.sqrt(a))


class LocalProjection:
    """Equirectangular metres around a reference point (accurate to <0.1% over a few km)."""

    def __init__(self, lat0: float, lon0: float):
        self.lat0, self.lon0 = lat0, lon0
        self.kx = math.cos(math.radians(lat0)) * math.pi * R_EARTH / 180
        self.ky = math.pi * R_EARTH / 180

    def xy(self, lon: float, lat: float) -> tuple[float, float]:
        return (lon - self.lon0) * self.kx, (lat - self.lat0) * self.ky


def _ring_xy(proj: LocalProjection, coords) -> list[tuple[float, float]]:
    return [proj.xy(c[0], c[1]) for c in coords]


def drone_stats(drone: dict, pts: list, events: list[dict], sim_status: str | None) -> dict:
    n = len(pts)
    if n == 0:
        return {"drone_id": drone["id"], "name": drone["name"], "source": drone["source"], "samples": 0, "first_t": None, "last_t": None,
                "flight_duration_s": None, "distance_m": None, "max_altitude_m": None, "max_speed_ms": None, "battery_start_pct": None,
                "battery_end_pct": None, "battery_used_pct": None, "telemetry_gaps": 0, "status": sim_status or "no telemetry recorded"}
    dist, air, gaps_n = 0.0, 0.0, 0
    for a, b in zip(pts, pts[1:]):
        dt = b[0] - a[0]
        if dt > GAP_S:
            gaps_n += 1
            continue  # never count distance/airtime across a gap
        dist += haversine_m(a[1], a[2], b[1], b[2])
        if a[3] >= 2.0 and b[3] >= 2.0:
            air += dt
    socs = [p[6] for p in pts if p[6] is not None]
    speeds = [p[4] for p in pts if p[4] is not None]
    soc0, soc1 = (socs[0], socs[-1]) if socs else (None, None)  # SITL tracks carry no battery: reported as not recorded
    failed = any(e["kind"] in ("sim_drone_failed", "sim_failure_injected") and e.get("drone_id") == drone["id"] for e in events)
    status = sim_status or ("failure recorded" if failed else "completed" if pts[-1][3] < 2.0 else "airborne at end of record")
    return {"drone_id": drone["id"], "name": drone["name"], "source": drone["source"], "samples": n, "first_t": pts[0][0], "last_t": pts[-1][0],
            "flight_duration_s": round(air, 1), "distance_m": round(dist, 1), "max_altitude_m": round(max(p[3] for p in pts), 1),
            "max_speed_ms": round(max(speeds), 2) if speeds else None, "battery_start_pct": soc0, "battery_end_pct": soc1,
            "battery_used_pct": round(soc0 - soc1, 1) if socs else None, "telemetry_gaps": gaps_n, "status": status}


def _swath(mission_config: dict) -> tuple[float | None, str | None]:
    flight = (mission_config or {}).get("flight") or {}
    alt = flight.get("altitude_m")
    if not alt:
        return None, None
    sensors = (mission_config or {}).get("sensors") or {}
    sensor = sensors.get("primary") if isinstance(sensors, dict) else (sensors[0] if sensors else None)
    return round(swath_width(sensor, float(alt)), 1), f"planned altitude {alt} m, sensor {sensor or 'default'}"


def coverage(ds: dict, mission_config: dict, missing: list[str]) -> dict:
    aoi = ds["mission"]["aoi"]
    swath, swath_src = _swath(mission_config)
    trajectories: dict[str, list[list[float]]] = {}
    for did, pts in ds["tracks"].items():
        step = max(1, len(pts) // 600)
        trajectories[did] = [[p[2], p[1]] for p in pts[::step]]
    aoi_area = covered = pct = None
    if aoi is None:
        missing.append("coverage: mission has no area of interest")
    else:
        poly = shape(aoi)
        c = poly.centroid
        proj = LocalProjection(c.y, c.x)
        poly_xy = Polygon(_ring_xy(proj, poly.exterior.coords))
        aoi_area = round(poly_xy.area, 1)
        if swath is None:
            missing.append("coverage: no planned altitude/sensor, covered area not computed")
        elif not any(len(v) > 1 for v in ds["tracks"].values()):
            missing.append("coverage: no trajectory recorded")
        else:
            lines = []
            for pts in ds["tracks"].values():
                airborne = [proj.xy(p[2], p[1]) for p in pts if p[3] >= 2.0]
                if len(airborne) > 1:
                    lines.append(LineString(airborne).buffer(swath / 2, cap_style="flat"))
            if lines:
                cov = unary_union(lines).intersection(poly_xy)
                covered = round(cov.area, 1)
                pct = round(100 * covered / aoi_area, 1) if aoi_area else None
            else:
                missing.append("coverage: no airborne trajectory segments")
    return {"aoi": aoi, "aoi_area_m2": aoi_area, "covered_area_m2": covered, "coverage_pct": pct, "swath_m": swath, "swath_source": swath_src,
            "geofences": ds["geofences"], "trajectories": trajectories}


def build_document(ds: dict, report_id: str, mission_config: dict, sections: list[str], sim_status: dict[str, str] | None = None) -> dict[str, Any]:
    sections = [s for s in SECTIONS if s in (sections or SECTIONS)] or list(SECTIONS)
    missing: list[str] = []
    m, tm = ds["mission"], ds["time"]
    incidents = [{"t": e["t"], "kind": e["kind"], "category": e.get("category", "event"), "severity": e["severity"], "drone_id": e.get("drone_id"),
                  "message": e["message"], "derived": bool(e.get("derived"))} for e in ds["events"]]
    drones = [drone_stats(d, ds["tracks"].get(d["id"], []), ds["events"], (sim_status or {}).get(d["id"])) for d in ds["drones"]]
    if not ds["drones"]:
        missing.append("drones: no drone was linked to this mission")
    for d in drones:
        if d["samples"] == 0:
            missing.append(f"telemetry: none recorded for {d['name']}")
    for d in ds["drones"]:
        if d.get("track_source") == "sitl_track":
            missing.append(f"{d['name']}: positions from the stored SITL track (1 s simulated-time samples, mapped to wall time via simulation "
                           "events); speed and battery were not stored for this run")
    detections = [{k: x[k] for k in ("id", "at", "t", "label", "confidence", "drone_id", "latitude", "longitude", "location_error", "provider",
                                     "review_status")} for x in ds["detections"]]
    battery = []
    for d in ds["drones"]:
        pts = ds["tracks"].get(d["id"], [])
        step = max(1, len(pts) // 400)
        battery.append({"drone_id": d["id"], "points": [{"t": p[0], "soc": p[6]} for p in pts[::step] if p[6] is not None],
                        "low_battery_events": [i for i in incidents if i["drone_id"] == d["id"] and i["category"] == "battery"],
                        "recovery_events": [i for i in incidents if i["drone_id"] == d["id"] and i["kind"].startswith(("recovery", "charging", "low_battery"))]})
    if not any(b["recovery_events"] for b in battery):
        missing.append("battery: no recovery or charging events recorded")
    return {
        "report_id": report_id,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "sections": sections,
        "summary": {"mission_id": m["id"], "name": m["name"], "type": m["type"], "status": m["status"], "execution_mode": m["execution_mode"],
                    "data_source": m["data_source"], "start": tm["start"], "end": tm["end"], "duration_s": tm["duration_s"],
                    "drone_count": len(ds["drones"]), "detection_count": len(detections), "incident_count": len(incidents)},
        "coverage": coverage(ds, mission_config, missing) if "coverage" in sections else None,
        "drones": drones if "drones" in sections else [],
        "detections": detections if "detections" in sections else [],
        "incidents": incidents if "incidents" in sections else [],
        "battery": battery if "battery" in sections else [],
        "missing": missing,
    }
