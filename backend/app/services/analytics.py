"""Analytics aggregation (Sprint 9.1) over the organization's real records.

Data sources (no synthetic values):
* missions / mission_state_history  - counts, outcomes, Gantt bars
* simulation_sessions / instances   - simulated runs (bars, tracks, distance, flight time)
* drone_telemetry (TimescaleDB)     - flight time, distance, battery, aggregated in SQL
* task_bundles (current CBBA plan)  - drone assignment and per-drone coverage share
* detections                        - counts, confidence, *operator review*
* flight_events                     - low-battery, link, geofence and recovery events

Definitions that matter (shown to the user next to each figure):
* Airborne time / distance come from consecutive telemetry samples less than
  10 s apart with both samples above 1 m. Simulated runs that never wrote
  telemetry contribute their recorded track instead (never both).
* Area covered = mission area (AOI) of completed missions; per-drone share is
  that area times the drone's coverage share in the mission's CBBA plan.
* Detection accuracy is computed **only** from human labels: an operator
  accepting a detection is a true positive, rejecting it a false positive, so
  precision = accepted / reviewed. Recall needs labelled *missed* objects,
  which the platform does not record -> reported as unavailable. Confidence is
  shown separately and never called accuracy.
* PX4/ArduPilot telemetry carries charge (state of charge) but not battery
  state of health, so "battery health" = charge level, usage and charge cycles.
* Every figure is split by source: simulation | hardware | demo.
"""
from __future__ import annotations

import csv
import io
import math
import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterable
from bisect import bisect_right

from sqlalchemy import text
from sqlalchemy.orm import Session

BUCKETS = ("day", "week", "month")
SOURCES = ("all", "simulation", "hardware", "demo")
GAP_S = 10.0
AIRBORNE_M = 1.0
CONF_BINS = 10
ACTIVE_WINDOW = timedelta(minutes=15)


@dataclass
class Range:
    start: datetime
    end: datetime
    bucket: str
    tz: str
    source: str
    keys: list[datetime] | None = None  # bucket starts (aware, UTC), computed by PostgreSQL in the org time zone

    @property
    def days(self) -> float:
        return (self.end - self.start).total_seconds() / 86400


def make_range(start: datetime | None, end: datetime | None, bucket: str | None, tz: str, source: str | None, db: Session | None = None) -> Range:
    now = datetime.now(timezone.utc)
    end = (end or now)
    start = start or (end - timedelta(days=30))
    if end.tzinfo is None:
        end = end.replace(tzinfo=timezone.utc)
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    if start >= end:
        raise ValueError("start must be before end")
    if end - start > timedelta(days=732):
        raise ValueError("range is limited to two years")
    b = bucket or ("day" if end - start <= timedelta(days=62) else "week" if end - start <= timedelta(days=366) else "month")
    if b not in BUCKETS:
        raise ValueError(f"bucket must be one of {', '.join(BUCKETS)}")
    s = source or "all"
    if s not in SOURCES:
        raise ValueError(f"source must be one of {', '.join(SOURCES)}")
    r = Range(start, end, b, tz or "UTC", s)
    if db is not None:
        if db.execute(text("SELECT 1 FROM pg_timezone_names WHERE name = :n"), {"n": r.tz}).first() is None:
            r.tz = "UTC"
        r.keys = [k for (k,) in db.execute(text(f"""
            SELECT g AT TIME ZONE :tz FROM generate_series(date_trunc('{b}', CAST(:s AS timestamptz) AT TIME ZONE :tz),
                                                             CAST(:e AS timestamptz) AT TIME ZONE :tz, interval '1 {b}') AS g"""),
            {"tz": r.tz, "s": start, "e": end})]
    return r


def _iso(v: Any) -> Any:
    if isinstance(v, datetime):
        return (v if v.tzinfo else v.replace(tzinfo=timezone.utc)).isoformat()
    return v


def bucket_keys(r: Range) -> list[datetime]:
    assert r.keys is not None, "make_range(..., db=...) computes the buckets"
    return r.keys


def _bucket_start(dt: datetime | None, r: Range) -> datetime | None:
    """The bucket containing `dt` (None when outside the range)."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    keys = bucket_keys(r)
    i = bisect_right(keys, dt) - 1
    return keys[i] if i >= 0 and dt < r.end else None


def _drone_source(simulated: bool, hardware: bool) -> str:
    return "hardware" if hardware else "simulation" if simulated else "demo"


def _src_ok(r: Range, src: str) -> bool:
    return r.source == "all" or r.source == src


# ------------------------------------------------------------------ shared loaders

def _drones(db: Session, org: uuid.UUID) -> dict[str, dict]:
    rows = db.execute(text("""SELECT id, name, simulated, hardware, active, battery, battery_cycles, last_telemetry_at, status
                              FROM drones WHERE organization_id = :org"""), {"org": org}).mappings().all()
    return {str(r["id"]): {**r, "id": str(r["id"]), "source": _drone_source(r["simulated"], r["hardware"])} for r in rows}


def _missions(db: Session, org: uuid.UUID, r: Range) -> list[dict]:
    """Missions whose activity window intersects the range (started missions by start/end,
    never-started ones by creation time), with their drones from the current plan."""
    rows = db.execute(text("""
        SELECT m.id, m.name, m.status, m.execution_mode, m.mission_type, m.created_at, m.start_time, m.end_time,
               CASE WHEN m.aoi_geometry IS NULL THEN NULL ELSE ST_Area(m.aoi_geometry) END AS aoi_m2
        FROM missions m
        WHERE m.organization_id = :org
          AND COALESCE(m.start_time, m.created_at AT TIME ZONE 'UTC') < :e
          AND COALESCE(m.end_time, CASE WHEN m.status = 'active' THEN now() END, m.start_time, m.created_at AT TIME ZONE 'UTC') >= :s
    """), {"org": org, "s": r.start, "e": r.end}).mappings().all()
    ids = [x["id"] for x in rows]
    bundles: dict[str, list[dict]] = defaultdict(list)
    if ids:
        for b in db.execute(text("""
            SELECT tb.mission_id, tb.drone_id, tb.coverage_pct, tb.distance_m, d.name AS drone_name, d.simulated, d.hardware
            FROM task_bundles tb JOIN mission_plans p ON p.id = tb.plan_id AND p.is_current
            LEFT JOIN drones d ON d.id = tb.drone_id
            WHERE tb.mission_id = ANY(:ids)"""), {"ids": ids}).mappings():
            bundles[str(b["mission_id"])].append(dict(b))
    out = []
    for m in rows:
        mid = str(m["id"])
        bs = bundles.get(mid, [])
        if m["execution_mode"] == "simulation":
            src = "simulation"
        elif any(b["hardware"] for b in bs):
            src = "hardware"
        else:
            src = "demo"
        if not _src_ok(r, src):
            continue
        out.append({**m, "id": mid, "source": src, "bundles": bs,
                    "created_at": m["created_at"].replace(tzinfo=timezone.utc) if m["created_at"] and m["created_at"].tzinfo is None else m["created_at"]})
    return out


def _telemetry_agg(db: Session, org: uuid.UUID, r: Range) -> list[dict]:
    """Per drone, per bucket: airborne seconds, distance, mean/min charge, charge used/gained."""
    return [dict(x) for x in db.execute(text(f"""
        WITH s AS (
          SELECT t.drone_id, t.timestamp, t.alt, t.soc, t.lat, t.lon,
                 lag(t.timestamp) OVER w AS pts, lag(t.alt) OVER w AS palt, lag(t.soc) OVER w AS psoc,
                 lag(t.lat) OVER w AS plat, lag(t.lon) OVER w AS plon
          FROM drone_telemetry t JOIN drones d ON d.id = t.drone_id
          WHERE d.organization_id = :org AND t.timestamp >= :s AND t.timestamp < :e
          WINDOW w AS (PARTITION BY t.drone_id ORDER BY t.timestamp)
        ), g AS (
          SELECT *, EXTRACT(EPOCH FROM timestamp - pts) AS gap FROM s
        )
        SELECT drone_id, date_trunc('{r.bucket}', timestamp AT TIME ZONE :tz) AT TIME ZONE :tz AS bucket, count(*) AS samples,
               avg(soc) AS avg_soc, min(soc) AS min_soc, max(timestamp) AS last_at,
               COALESCE(sum(CASE WHEN gap <= {GAP_S} AND alt > {AIRBORNE_M} AND palt > {AIRBORNE_M} THEN gap END), 0) AS airborne_s,
               COALESCE(sum(CASE WHEN gap <= {GAP_S} AND alt > {AIRBORNE_M} AND palt > {AIRBORNE_M}
                                 THEN ST_DistanceSphere(ST_MakePoint(lon, lat), ST_MakePoint(plon, plat)) END), 0) AS distance_m,
               COALESCE(sum(CASE WHEN gap <= 60 AND soc < psoc THEN psoc - soc END), 0) AS used_pct,
               COALESCE(sum(CASE WHEN gap <= 600 AND soc > psoc + 0.5 THEN soc - psoc END), 0) AS charged_pct
        FROM g GROUP BY 1, 2
    """), {"org": org, "s": r.start, "e": r.end, "tz": r.tz}).mappings()]


def _sim_tracks(db: Session, org: uuid.UUID, r: Range) -> list[dict]:
    """Simulated instances in range that have NO telemetry rows in their own window
    (otherwise telemetry already counts them)."""
    rows = db.execute(text("""
        SELECT i.drone_id, i.track, i.stats, s.started_at, s.ended_at, s.id AS session_id
        FROM simulation_drone_instances i JOIN simulation_sessions s ON s.id = i.session_id
        WHERE s.organization_id = :org AND s.started_at IS NOT NULL AND s.started_at < :e
          AND COALESCE(s.ended_at, now()) >= :s
          AND NOT EXISTS (SELECT 1 FROM drone_telemetry t WHERE t.drone_id = i.drone_id
                          AND t.timestamp BETWEEN s.started_at AND COALESCE(s.ended_at, now()))
    """), {"org": org, "s": r.start, "e": r.end}).mappings().all()
    out = []
    for x in rows:
        track = x["track"] or []
        air, dist = 0.0, 0.0
        for a, b in zip(track, track[1:]):
            try:
                dt = float(b[0]) - float(a[0])
                if 0 < dt <= GAP_S * 3 and float(a[3]) > AIRBORNE_M and float(b[3]) > AIRBORNE_M:
                    air += dt
                    dist += _hav(float(a[1]), float(a[2]), float(b[1]), float(b[2]))
            except (TypeError, ValueError, IndexError):
                continue
        stats = x["stats"] or {}
        if stats.get("distance_m"):
            dist = float(stats["distance_m"])  # simulator's own odometry is finer than the downsampled track
        out.append({"drone_id": str(x["drone_id"]), "at": x["started_at"], "airborne_s": air, "distance_m": dist,
                    "battery_start": stats.get("battery_start"), "battery_end": stats.get("battery_end"),
                    "session_id": str(x["session_id"])})
    return out


def _hav(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * 6_371_000 * math.asin(min(1.0, math.sqrt(a)))


def _detections(db: Session, org: uuid.UUID, r: Range) -> list[dict]:
    return [dict(x) for x in db.execute(text("""
        SELECT d.id, d.label, d.confidence, d.review_status, d.provider, d.inferred_at, d.mission_id,
               dr.simulated, dr.hardware
        FROM detections d LEFT JOIN drones dr ON dr.id = d.drone_id
        WHERE d.organization_id = :org AND d.inferred_at >= :s AND d.inferred_at < :e
    """), {"org": org, "s": r.start, "e": r.end}).mappings()]


def _events(db: Session, org: uuid.UUID, r: Range, kinds: Iterable[str]) -> list[dict]:
    return [dict(x) for x in db.execute(text("""
        SELECT id, kind, severity, source, drone_id, mission_id, occurred_at, message
        FROM flight_events WHERE organization_id = :org AND occurred_at >= :s AND occurred_at < :e AND kind = ANY(:k)
        ORDER BY occurred_at
    """), {"org": org, "s": r.start, "e": r.end, "k": list(kinds)}).mappings()]


def _range_meta(r: Range) -> dict:
    return {"start": r.start.isoformat(), "end": r.end.isoformat(), "bucket": r.bucket, "timezone": r.tz, "source": r.source}


def _flight_totals(db: Session, org: uuid.UUID, r: Range, drones: dict[str, dict]) -> dict[str, dict]:
    """per drone: airborne_s, distance_m (telemetry + telemetry-less simulated runs)."""
    per: dict[str, dict] = defaultdict(lambda: {"airborne_s": 0.0, "distance_m": 0.0, "telemetry_samples": 0})
    for row in _telemetry_agg(db, org, r):
        d = drones.get(str(row["drone_id"]))
        if d is None or not _src_ok(r, d["source"]):
            continue
        p = per[d["id"]]
        p["airborne_s"] += float(row["airborne_s"])
        p["distance_m"] += float(row["distance_m"])
        p["telemetry_samples"] += int(row["samples"])
    for t in _sim_tracks(db, org, r):
        d = drones.get(t["drone_id"])
        if d is None or not _src_ok(r, d["source"]):
            continue
        per[d["id"]]["airborne_s"] += t["airborne_s"]
        per[d["id"]]["distance_m"] += t["distance_m"]
    return per


# ------------------------------------------------------------------ KPIs

def kpis(db: Session, org: uuid.UUID, r: Range) -> dict:
    drones = _drones(db, org)
    missions = _missions(db, org, r)
    flights = _flight_totals(db, org, r, drones)
    dets = [d for d in _detections(db, org, r) if _src_ok(r, _drone_source(bool(d["simulated"]), bool(d["hardware"])))]
    now = datetime.now(timezone.utc)

    def by_source(items: list[dict], key=lambda x: x["source"]) -> dict:
        c: dict[str, int] = defaultdict(int)
        for i in items:
            c[key(i)] += 1
        return dict(c)

    completed = [m for m in missions if m["status"] == "completed"]
    failed = [m for m in missions if m["status"] == "aborted"]
    fleet = [d for d in drones.values() if d["active"] and _src_ok(r, d["source"])]
    active_now = [d for d in fleet if d["last_telemetry_at"] and now - d["last_telemetry_at"] <= ACTIVE_WINDOW]
    reviewed = [d for d in dets if d["review_status"] in ("accepted", "rejected")]
    accepted = sum(1 for d in reviewed if d["review_status"] == "accepted")
    air_s = sum(v["airborne_s"] for v in flights.values())
    dist_m = sum(v["distance_m"] for v in flights.values())
    socs = [float(d["battery"]) for d in fleet if d["battery"] is not None and d["last_telemetry_at"]]
    low_batt = _events(db, org, r, ("battery_low", "low_battery"))
    flights_by_src: dict[str, float] = defaultdict(float)
    for did, v in flights.items():
        flights_by_src[drones[did]["source"]] += v["airborne_s"] / 3600
    return {
        "range": _range_meta(r),
        "total_missions": {"value": len(missions), "by_source": by_source(missions)},
        "completed_missions": {"value": len(completed), "by_source": by_source(completed)},
        "failed_missions": {"value": len(failed), "by_source": by_source(failed), "definition": "missions that ended aborted"},
        "flight_hours": {"value": round(air_s / 3600, 3), "unit": "h", "by_source": {k: round(v, 3) for k, v in flights_by_src.items()},
                         "available": bool(flights), "definition": "airborne time from telemetry (or simulator track when no telemetry was stored)"},
        "distance_km": {"value": round(dist_m / 1000, 3), "unit": "km", "available": bool(flights),
                        "definition": "airborne distance between consecutive position samples < 10 s apart"},
        "drones_registered": {"value": len(fleet), "by_source": by_source(fleet)},
        "drones_active": {"value": len(active_now), "by_source": by_source(active_now),
                          "definition": "reported telemetry in the last 15 minutes (independent of the date range)"},
        "detections": {"value": len(dets), "by_review": {s: sum(1 for d in dets if d["review_status"] == s) for s in ("pending", "accepted", "rejected")}},
        "detection_accuracy": {
            "available": bool(reviewed), "precision": round(accepted / len(reviewed), 4) if reviewed else None,
            "reviewed": len(reviewed), "recall": None,
            "definition": "precision from operator review (accepted = true positive, rejected = false positive). "
                          "Recall is unavailable: missed objects are not labelled. Confidence is not accuracy."},
        "battery_health": {
            "available": bool(socs), "average_charge_pct": round(sum(socs) / len(socs), 1) if socs else None,
            "average_cycles": round(sum(int(d["battery_cycles"] or 0) for d in fleet) / len(fleet), 1) if fleet else None,
            "low_battery_events": len(low_batt),
            "definition": "current charge of reporting drones; state of health is not reported by the flight controllers"},
    }


# ------------------------------------------------------------------ coverage

def coverage(db: Session, org: uuid.UUID, r: Range) -> dict:
    missions = [m for m in _missions(db, org, r) if m["status"] == "completed" and m["end_time"] and r.start <= m["end_time"] < r.end]
    keys = bucket_keys(r)
    idx = {k: i for i, k in enumerate(keys)}
    rows = [{"bucket": k.isoformat(), "area_km2": 0.0, "missions": 0, "mission_ids": [], "cumulative_km2": 0.0} for k in keys]
    per_mission, per_drone = [], defaultdict(lambda: {"area_km2": 0.0, "missions": 0, "name": None, "source": None})
    no_area = 0
    for m in sorted(missions, key=lambda x: x["end_time"]):
        area = (m["aoi_m2"] or 0) / 1e6
        if not m["aoi_m2"]:
            no_area += 1
        i = idx.get(_bucket_start(m["end_time"], r))
        if i is not None:
            rows[i]["area_km2"] += area
            rows[i]["missions"] += 1
            rows[i]["mission_ids"].append(m["id"])
        per_mission.append({"mission_id": m["id"], "name": m["name"], "completed_at": _iso(m["end_time"]), "area_km2": round(area, 4),
                            "source": m["source"]})
        total_share = sum(float(b["coverage_pct"] or 0) for b in m["bundles"]) or 0
        for b in m["bundles"]:
            if not b["drone_id"]:
                continue
            share = (float(b["coverage_pct"] or 0) / total_share) if total_share else 0
            pd = per_drone[str(b["drone_id"])]
            pd["area_km2"] += area * share
            pd["missions"] += 1
            pd["name"] = b["drone_name"]
            pd["source"] = _drone_source(bool(b["simulated"]), bool(b["hardware"]))
    cum = 0.0
    for row in rows:
        cum += row["area_km2"]
        row["area_km2"] = round(row["area_km2"], 4)
        row["cumulative_km2"] = round(cum, 4)
    return {"range": _range_meta(r), "buckets": rows, "missions": per_mission,
            "drones": [{"drone_id": k, **{**v, "area_km2": round(v["area_km2"], 4)}} for k, v in sorted(per_drone.items(), key=lambda kv: -kv[1]["area_km2"])],
            "total_km2": round(cum, 4), "missions_without_area": no_area,
            "definition": "area of the mission AOI for missions completed in the bucket; per-drone share from the CBBA plan's coverage split"}


# ------------------------------------------------------------------ detections

def detections(db: Session, org: uuid.UUID, r: Range) -> dict:
    dets = [d for d in _detections(db, org, r) if _src_ok(r, _drone_source(bool(d["simulated"]), bool(d["hardware"])))]
    keys = bucket_keys(r)
    idx = {k: i for i, k in enumerate(keys)}
    labels = sorted({d["label"] for d in dets})
    trend = [{"bucket": k.isoformat(), **{lab: 0 for lab in labels}, "accepted": 0, "rejected": 0} for k in keys]
    by_label: dict[str, dict] = {lab: {"label": lab, "count": 0, "accepted": 0, "rejected": 0, "pending": 0, "mean_confidence": 0.0} for lab in labels}
    hist = [{"from": i / CONF_BINS, "to": (i + 1) / CONF_BINS, "count": 0} for i in range(CONF_BINS)]
    models: dict[str, dict] = {}
    for d in dets:
        lab = d["label"]
        bl = by_label[lab]
        bl["count"] += 1
        bl[d["review_status"]] = bl.get(d["review_status"], 0) + 1
        bl["mean_confidence"] += float(d["confidence"])
        hist[min(CONF_BINS - 1, int(float(d["confidence"]) * CONF_BINS))]["count"] += 1
        i = idx.get(_bucket_start(d["inferred_at"], r))
        if i is not None:
            trend[i][lab] += 1
            if d["review_status"] in ("accepted", "rejected"):
                trend[i][d["review_status"]] += 1
        m = models.setdefault(d["provider"], {"model": d["provider"], "detections": 0, "accepted": 0, "rejected": 0})
        m["detections"] += 1
        if d["review_status"] in ("accepted", "rejected"):
            m[d["review_status"]] += 1
    for bl in by_label.values():
        bl["mean_confidence"] = round(bl["mean_confidence"] / bl["count"], 4) if bl["count"] else None
        rev = bl["accepted"] + bl["rejected"]
        bl["reviewed_precision"] = round(bl["accepted"] / rev, 4) if rev else None
    for t in trend:
        rev = t["accepted"] + t["rejected"]
        t["reviewed_precision"] = round(t["accepted"] / rev, 4) if rev else None
    for m in models.values():
        rev = m["accepted"] + m["rejected"]
        m["reviewed"] = rev
        m["reviewed_precision"] = round(m["accepted"] / rev, 4) if rev else None
        m["recall"] = None
    return {"range": _range_meta(r), "labels": labels, "by_label": list(by_label.values()), "confidence_histogram": hist,
            "trend": trend, "models": sorted(models.values(), key=lambda m: -m["detections"]), "total": len(dets),
            "definition": "precision from operator review only; recall unavailable (missed objects are not labelled); "
                          "the confidence histogram is the model's own score, not accuracy"}


# ------------------------------------------------------------------ battery

def battery(db: Session, org: uuid.UUID, r: Range) -> dict:
    drones = _drones(db, org)
    keys = bucket_keys(r)
    idx = {k: i for i, k in enumerate(keys)}
    series: dict[str, list] = {}
    per: dict[str, dict] = {}
    for row in _telemetry_agg(db, org, r):
        d = drones.get(str(row["drone_id"]))
        if d is None or not _src_ok(r, d["source"]):
            continue
        i = idx.get(row["bucket"])
        if i is None:
            continue
        s = series.setdefault(d["id"], [None] * len(keys))
        s[i] = round(float(row["avg_soc"]), 2)
        p = per.setdefault(d["id"], {"drone_id": d["id"], "name": d["name"], "source": d["source"], "used_pct": 0.0, "charged_pct": 0.0,
                                     "min_pct": 100.0, "airborne_h": 0.0, "cycles": int(d["battery_cycles"] or 0),
                                     "current_pct": float(d["battery"]) if d["battery"] is not None else None})
        p["used_pct"] += float(row["used_pct"])
        p["charged_pct"] += float(row["charged_pct"])
        p["min_pct"] = min(p["min_pct"], float(row["min_soc"]))
        p["airborne_h"] += float(row["airborne_s"]) / 3600
    for t in _sim_tracks(db, org, r):
        d = drones.get(t["drone_id"])
        if d is None or not _src_ok(r, d["source"]) or t["battery_start"] is None or t["battery_end"] is None:
            continue
        p = per.setdefault(d["id"], {"drone_id": d["id"], "name": d["name"], "source": d["source"], "used_pct": 0.0, "charged_pct": 0.0,
                                     "min_pct": 100.0, "airborne_h": 0.0, "cycles": int(d["battery_cycles"] or 0),
                                     "current_pct": float(d["battery"]) if d["battery"] is not None else None})
        p["used_pct"] += max(0.0, float(t["battery_start"]) - float(t["battery_end"]))
        p["min_pct"] = min(p["min_pct"], float(t["battery_end"]))
        p["airborne_h"] += t["airborne_s"] / 3600
    for p in per.values():
        p["used_pct_per_hour"] = round(p["used_pct"] / p["airborne_h"], 2) if p["airborne_h"] > 0.01 else None
        for k in ("used_pct", "charged_pct", "airborne_h"):
            p[k] = round(p[k], 3)
    events = _events(db, org, r, ("battery_low", "low_battery", "safe_site_selected", "safe_site_landed", "safe_site_unavailable"))
    avg = []
    for i in range(len(keys)):
        vals = [s[i] for s in series.values() if s[i] is not None]
        avg.append(round(sum(vals) / len(vals), 2) if vals else None)
    return {"range": _range_meta(r), "buckets": [k.isoformat() for k in keys], "average_pct": avg,
            "series": [{"drone_id": k, "name": drones[k]["name"], "source": drones[k]["source"], "values": v} for k, v in series.items()],
            "drones": sorted(per.values(), key=lambda p: -p["used_pct"]),
            "low_battery_events": [{**{k: _iso(v) for k, v in e.items()}, "id": str(e["id"]), "drone_id": str(e["drone_id"]) if e["drone_id"] else None,
                                    "mission_id": str(e["mission_id"]) if e["mission_id"] else None} for e in events],
            "definition": "charge from telemetry (state of charge). Used = sum of charge drops; charged = rises after a pause "
                          "(charging/battery swap). State of health is not reported by the flight controllers."}


# ------------------------------------------------------------------ timeline (Gantt)

def timeline(db: Session, org: uuid.UUID, r: Range) -> dict:
    missions = _missions(db, org, r)
    now = datetime.now(timezone.utc)
    bars = []
    for m in missions:
        start = m["start_time"]
        end = m["end_time"] or (now if m["status"] == "active" else None)
        planned = False
        if start is None:
            start, end, planned = m["created_at"], m["created_at"], True
        drones = [{"drone_id": str(b["drone_id"]), "name": b["drone_name"]} for b in m["bundles"] if b["drone_id"]]
        bars.append({"kind": "mission", "id": m["id"], "mission_id": m["id"], "name": m["name"], "status": m["status"],
                     "source": m["source"], "start": _iso(start), "end": _iso(end), "planned_only": planned, "drones": drones})
    sims = db.execute(text("""
        SELECT s.id, s.mission_id, s.state, s.started_at, s.ended_at, m.name,
               array_remove(array_agg(DISTINCT d.name), NULL) AS drones
        FROM simulation_sessions s JOIN missions m ON m.id = s.mission_id
        LEFT JOIN simulation_drone_instances i ON i.session_id = s.id LEFT JOIN drones d ON d.id = i.drone_id
        WHERE s.organization_id = :org AND s.started_at IS NOT NULL AND s.started_at < :e AND COALESCE(s.ended_at, now()) >= :s
        GROUP BY s.id, m.name
    """), {"org": org, "s": r.start, "e": r.end}).mappings().all()
    if _src_ok(r, "simulation"):
        for s in sims:
            bars.append({"kind": "simulation_run", "id": str(s["id"]), "mission_id": str(s["mission_id"]), "name": f"{s['name']} (sim run)",
                         "status": s["state"], "source": "simulation", "start": _iso(s["started_at"]), "end": _iso(s["ended_at"] or now),
                         "planned_only": False, "drones": [{"drone_id": None, "name": n} for n in (s["drones"] or [])]})
    recov = _events(db, org, r, ("safety_command", "safe_site_selected", "safe_site_landed", "geofence_response"))
    markers = [{"id": str(e["id"]), "kind": e["kind"], "at": _iso(e["occurred_at"]), "mission_id": str(e["mission_id"]) if e["mission_id"] else None,
                "drone_id": str(e["drone_id"]) if e["drone_id"] else None, "message": e["message"]} for e in recov]
    bars.sort(key=lambda b: b["start"] or "")
    return {"range": _range_meta(r), "bars": bars, "recovery_markers": markers,
            "definition": "mission bars run from start to end (active missions to now); never-started missions are shown as planned markers; "
                          "simulation runs are separate bars; charging periods are not recorded by the platform"}


# ------------------------------------------------------------------ CSV

def _w(rows: list[list], meta: dict, header: list[str], units: dict[str, str] | None = None) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["# Drone MatrX analytics export"])
    for k in ("chart", "start", "end", "bucket", "timezone", "source"):
        if k in meta:
            w.writerow([f"# {k}", meta[k]])
    if units:
        w.writerow(["# units"] + [f"{k}={v}" for k, v in units.items()])
    w.writerow(header)
    for row in rows:
        w.writerow([_csv_cell(c) for c in row])
    return buf.getvalue()


def _csv_cell(c):
    """Spreadsheet formula injection guard: text starting with = + - @ TAB CR gets a ' prefix.
    (Numbers stay numbers, so negative values are not altered.)"""
    if c is None:
        return ""
    if isinstance(c, str) and c[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + c
    return c


def to_csv(chart: str, data: dict) -> str:
    meta = {"chart": chart, **data.get("range", {})}
    if chart == "kpis":
        rows = []
        for k, v in data.items():
            if k == "range":
                continue
            if "value" in v:
                rows.append([k, v["value"], v.get("unit", "count"), v.get("definition", "")])
            for sk, sv in (v.get("by_source") or {}).items():
                rows.append([f"{k}.{sk}", sv, v.get("unit", "count"), ""])
        acc = data["detection_accuracy"]
        rows.append(["detection_accuracy.precision", acc["precision"], "ratio", acc["definition"]])
        rows.append(["detection_accuracy.reviewed", acc["reviewed"], "count", ""])
        bh = data["battery_health"]
        rows += [["battery_health.average_charge_pct", bh["average_charge_pct"], "%", bh["definition"]],
                 ["battery_health.average_cycles", bh["average_cycles"], "cycles", ""],
                 ["battery_health.low_battery_events", bh["low_battery_events"], "count", ""]]
        return _w(rows, meta, ["metric", "value", "unit", "definition"])
    if chart == "coverage":
        rows = [[b["bucket"], b["missions"], b["area_km2"], b["cumulative_km2"], " ".join(b["mission_ids"])] for b in data["buckets"]]
        return _w(rows, meta, ["bucket_start", "missions_completed", "area_km2", "cumulative_area_km2", "mission_ids"], {"area": "km2"})
    if chart == "detections":
        rows = [[x["label"], x["count"], x["accepted"], x["rejected"], x["pending"], x["mean_confidence"], x["reviewed_precision"]] for x in data["by_label"]]
        rows += [[f"confidence {h['from']:.1f}-{h['to']:.1f}", h["count"], "", "", "", "", ""] for h in data["confidence_histogram"]]
        return _w(rows, meta, ["category", "detections", "accepted", "rejected", "pending", "mean_confidence", "reviewed_precision"],
                  {"confidence": "model score 0-1 (not accuracy)", "reviewed_precision": "accepted/(accepted+rejected)"})
    if chart == "battery":
        rows = [[b, s["name"], s["source"], s["values"][i]] for s in data["series"] for i, b in enumerate(data["buckets"]) if s["values"][i] is not None]
        rows += [["total", p["name"], p["source"], "", p["used_pct"], p["charged_pct"], p["min_pct"], p["airborne_h"], p["used_pct_per_hour"], p["cycles"]]
                 for p in data["drones"]]
        return _w(rows, meta, ["bucket_start", "drone", "source", "average_charge_pct", "charge_used_pct", "charge_gained_pct", "min_charge_pct",
                               "airborne_h", "used_pct_per_airborne_h", "cycles"], {"charge": "%", "time": "h"})
    if chart == "timeline":
        rows = [[b["kind"], b["name"], b["status"], b["source"], b["start"], b["end"], b["planned_only"], "; ".join(d["name"] or "" for d in b["drones"]), b["mission_id"]]
                for b in data["bars"]]
        return _w(rows, meta, ["kind", "name", "status", "source", "start_utc", "end_utc", "planned_only", "drones", "mission_id"])
    raise ValueError(chart)
