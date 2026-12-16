"""Sprint 10.2: summarise 16-drone stress runs written by scripts/stress16.py.

For every run JSON in --runs-dir it re-reads the session's telemetry from the stress
database and computes the separation more strictly than the per-second figure in the
run file: positions are paired only when the two samples are at most --pair-dt-s apart,
and every close approach (< --close-m) is listed with the drones, time and altitudes.
Memory CSVs are summarised per column (start / end / max, and the backend's trend).

    python scripts/stress_summary.py --runs-dir ../documents/sprint10/stress/runs10
"""
from __future__ import annotations

import argparse
import csv
import glob
import itertools
import json
import math
import os
import statistics
from bisect import bisect_left
from datetime import datetime

from sqlalchemy import create_engine, text


def metres(a: dict, b: dict) -> float:
    dy = (a["lat"] - b["lat"]) * 111_320.0
    dx = (a["lon"] - b["lon"]) * 111_320.0 * math.cos(math.radians(a["lat"]))
    return math.sqrt(dx * dx + dy * dy + (a["alt"] - b["alt"]) ** 2)


def separation(engine, session_id: str, pair_dt_s: float, close_m: float, min_alt_m: float) -> dict:
    with engine.connect() as c:
        s = c.execute(text("SELECT started_at, ended_at FROM simulation_sessions WHERE id = :s"), {"s": session_id}).mappings().one()
        rows = c.execute(text("""
            SELECT d.name, t.timestamp, t.lat, t.lon, t.alt
            FROM drone_telemetry t JOIN simulation_drone_instances i ON i.drone_id = t.drone_id AND i.session_id = :s
            JOIN drones d ON d.id = t.drone_id
            WHERE t.timestamp BETWEEN :a AND :b AND t.alt > :alt ORDER BY t.timestamp"""),
                         {"s": session_id, "a": s["started_at"], "b": s["ended_at"], "alt": min_alt_m}).mappings().all()
    per: dict[str, list] = {}
    for r in rows:
        per.setdefault(r["name"], []).append(r)
    times = {n: [r["timestamp"].timestamp() for r in rs] for n, rs in per.items()}
    best = None
    close: list[dict] = []
    for a, b in itertools.combinations(sorted(per), 2):
        tb = times[b]
        episode = None
        for ra in per[a]:
            t = ra["timestamp"].timestamp()
            j = bisect_left(tb, t)
            cand = [k for k in (j - 1, j) if 0 <= k < len(tb) and abs(tb[k] - t) <= pair_dt_s]
            if not cand:
                continue
            rb = per[b][min(cand, key=lambda k: abs(tb[k] - t))]
            d = metres(ra, rb)
            rec = {"distance_m": round(d, 2), "pair": [a, b], "utc": ra["timestamp"].isoformat(),
                   "alt_m": [round(ra["alt"], 1), round(rb["alt"], 1)], "dt_s": round(abs(rb["timestamp"].timestamp() - t), 2)}
            if best is None or d < best["distance_m"]:
                best = rec
            if d < close_m:
                if episode is None or t - episode["_t"] > 10:  # a new approach after 10 s apart
                    episode = {**rec, "_t": t}
                    close.append(episode)
                elif d < episode["distance_m"]:
                    episode.update({**rec, "_t": t})
                else:
                    episode["_t"] = t
    for e in close:
        e.pop("_t", None)
    return {"airborne_samples": len(rows), "min": best, "close_approaches": sorted(close, key=lambda e: e["distance_m"])}


def memory(path: str) -> dict:
    with open(path, newline="") as f:
        rows = list(csv.DictReader(f))
    out: dict = {"samples": len(rows), "from": rows[0]["utc"] if rows else None, "to": rows[-1]["utc"] if rows else None}
    for col in ("backend_rss_mb", "px4_processes", "px4_rss_mb", "simhost_mb", "db_mb", "nats_mb"):
        vals = [float(r[col]) for r in rows if r.get(col) not in (None, "")]
        if vals:
            out[col] = {"start": vals[0], "end": vals[-1], "min": min(vals), "max": max(vals), "median": round(statistics.median(vals), 1)}
    # backend trend: least-squares slope in MB per hour over the whole file
    pts = [(datetime.fromisoformat(r["utc"]).timestamp(), float(r["backend_rss_mb"])) for r in rows if r.get("backend_rss_mb")]
    if len(pts) > 2:
        mx = statistics.mean(p[0] for p in pts)
        my = statistics.mean(p[1] for p in pts)
        den = sum((p[0] - mx) ** 2 for p in pts)
        out["backend_rss_slope_mb_per_h"] = round(sum((p[0] - mx) * (p[1] - my) for p in pts) / den * 3600, 2) if den else None
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs-dir", required=True)
    ap.add_argument("--db", default=os.environ.get("STRESS_DATABASE_URL", "postgresql+psycopg2://dronematrx:dronematrx@localhost:5433/dronematrx_stress"))
    ap.add_argument("--pair-dt-s", type=float, default=0.3)
    ap.add_argument("--close-m", type=float, default=5.0)
    ap.add_argument("--min-alt-m", type=float, default=5.0)
    a = ap.parse_args()
    engine = create_engine(a.db)
    runs = []
    for p in sorted(glob.glob(os.path.join(a.runs_dir, "run_*.json"))):
        r = json.load(open(p))
        e = r.get("event_counts", {})
        sep = separation(engine, r["session_id"], a.pair_dt_s, a.close_m, a.min_alt_m) if r.get("session_id") else {}
        runs.append({
            "run": r["label"], "final_state": r.get("final_state"), "altitude_layers": r.get("altitude_layers", 1),
            "tasks": r.get("tasks"), "planning_s": r.get("planning_s"), "startup_to_running_s": r.get("startup_to_running_s"),
            "run_s": r.get("run_s"), "cbba": r.get("cbba"),
            "reallocations": [{k: x.get(k) for k in ("type", "latency_s", "moved_tasks", "response")} for x in r.get("reallocations", [])],
            "comm_lost": e.get("comm_lost", 0), "drone_left_mission": e.get("drone_left_mission", 0),
            "telemetry_min_rate_hz": (r.get("telemetry") or {}).get("min_rate_hz"),
            "separation": sep, "leftover_px4_processes": r.get("leftover_px4_processes_after_stop"),
        })
    mem = {os.path.basename(p): memory(p) for p in sorted(glob.glob(os.path.join(a.runs_dir, "memory_*.csv")))}
    summary = {"runs": runs, "memory": mem, "method": {"pair_dt_s": a.pair_dt_s, "close_m": a.close_m, "min_alt_m": a.min_alt_m}}
    with open(os.path.join(a.runs_dir, "summary.json"), "w") as f:
        json.dump(summary, f, indent=2, default=str)

    lines = ["| Run | State | Tasks done | Startup s | Flight s | Kill re-alloc s | Battery re-alloc s | comm_lost | left mission | Min sep m (pair, alt) | Close < 5 m | PX4 left |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in runs:
        lat = {x["type"]: x["latency_s"] for x in r["reallocations"]}
        m = (r["separation"] or {}).get("min") or {}
        sep = f"{m.get('distance_m')} ({'/'.join(m.get('pair', []))}, {'/'.join(str(x) for x in m.get('alt_m', []))} m)" if m else "-"
        t = r["tasks"] or {}
        lines.append(f"| {r['run'][-2:]} | {r['final_state']} | {t.get('completed')}/{t.get('total')} | {r['startup_to_running_s']} | {r['run_s']} | "
                     f"{lat.get('kill')} | {lat.get('battery')} | {r['comm_lost']} | {r['drone_left_mission']} | {sep} | "
                     f"{len((r['separation'] or {}).get('close_approaches', []))} | {r['leftover_px4_processes']} |")
    with open(os.path.join(a.runs_dir, "summary.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print("\n".join(lines))
    print(json.dumps(mem, indent=1))


if __name__ == "__main__":
    main()
