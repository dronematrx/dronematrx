"""CSV exports: one well-formed table per file (RFC 4180, UTF-8, header row)."""
from __future__ import annotations

import csv
import io

TELEMETRY_HEADER = ["drone_id", "t_s", "latitude", "longitude", "altitude_m", "speed_ms", "heading_deg", "battery_pct", "link_type"]
DETECTION_HEADER = ["id", "at", "t_s", "drone_id", "label", "confidence", "latitude", "longitude", "location_error", "provider", "review_status"]
EVENT_HEADER = ["t_s", "kind", "category", "severity", "drone_id", "message", "derived"]
DRONE_HEADER = ["drone_id", "name", "source", "samples", "flight_duration_s", "distance_m", "max_altitude_m", "max_speed_ms",
                "battery_start_pct", "battery_end_pct", "battery_used_pct", "telemetry_gaps", "status"]


def _csv(header: list[str], rows) -> bytes:
    buf = io.StringIO(newline="")
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(header)
    for r in rows:
        w.writerow(["" if v is None else v for v in r])
    return buf.getvalue().encode("utf-8")


def _safe(v):
    """Neutralise spreadsheet formula injection in free-text cells."""
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + v
    return v


def tables(ds: dict, doc: dict) -> dict[str, bytes]:
    tel = ((did, *p) for did, pts in ds["tracks"].items() for p in pts)
    det = ((d["id"], d["at"], d["t"], d["drone_id"], _safe(d["label"]), d["confidence"], d["latitude"], d["longitude"], _safe(d["location_error"]),
            d["provider"], d["review_status"]) for d in doc["detections"])
    ev = ((i["t"], i["kind"], i["category"], i["severity"], i["drone_id"], _safe(i["message"]), str(i["derived"]).lower()) for i in doc["incidents"])
    dr = ([d[k] for k in DRONE_HEADER] for d in doc["drones"])
    return {"telemetry.csv": _csv(TELEMETRY_HEADER, tel), "detections.csv": _csv(DETECTION_HEADER, det),
            "events.csv": _csv(EVENT_HEADER, ev), "drones.csv": _csv(DRONE_HEADER, ([_safe(x) for x in r] for r in dr))}
