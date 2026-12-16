"""Sprint 10.2: 16-drone simulation stress test (PX4 SIH, no Gazebo).

Drives the real backend (API) and simulation host exactly like an operator would:
wizard -> stage 16 simulated drones -> CBBA -> session (physics=sih) -> world ->
preflight -> start -> failure injection -> run to the end -> report.

    python scripts/stress16.py --api http://localhost:8020 --runs 10 --out ../documents/sprint10/stress
    python scripts/stress16.py --api http://localhost:8020 --soak-minutes 60 --out ...   (memory soak)

Per run it records: start-up time, PX4 instances ready, failure-injection -> CBBA
re-allocation latency and what moved, task completion, per-drone telemetry rate
(from TimescaleDB), minimum pairwise separation of airborne drones, leftover
processes after stop. A sampler thread records memory (backend process, PX4
processes, simhost / database / NATS containers) every 15 s for the whole run.

Everything measured here is SIMULATED (PX4 SIH physics). It is not hardware evidence.
"""
from __future__ import annotations

import argparse
import csv
import itertools
import json
import math
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx
from sqlalchemy import create_engine, text

PASSWORD = os.environ.get("SEED_PASSWORD", "DroneMatrx@2026")
SIMHOST = os.environ.get("SIMHOST_URL", "http://localhost:8100")
LAT0, LON0 = 23.2450, 72.6550  # open ground east of the seeded HQ, clear of the seeded NFZ


def aoi(half_m: float) -> dict:
    dlat = half_m / 111_320
    dlon = half_m / (111_320 * math.cos(math.radians(LAT0)))
    ring = [[LON0 - dlon, LAT0 - dlat], [LON0 + dlon, LAT0 - dlat], [LON0 + dlon, LAT0 + dlat], [LON0 - dlon, LAT0 + dlat], [LON0 - dlon, LAT0 - dlat]]
    return {"type": "Polygon", "coordinates": [ring]}


def hav(a: tuple[float, float], b: tuple[float, float]) -> float:
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    x = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(b[1] - a[1]) / 2) ** 2
    return 2 * 6_371_000 * math.asin(math.sqrt(x))


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Api:
    """API client that signs in again when its access token expires (60 min), so long
    batches and soaks keep working."""

    def __init__(self, base: str, email: str):
        self.c = httpx.Client(base_url=base, timeout=120)
        self.email = email
        self.login()

    def login(self) -> None:
        r = self.c.post("/auth/login", json={"email": self.email, "password": PASSWORD})
        r.raise_for_status()
        self.c.headers["Authorization"] = f"Bearer {r.json()['access_token']}"

    def _send(self, method: str, p: str, **kw) -> httpx.Response:
        r = self.c.request(method, p, **kw)
        if r.status_code == 401:
            self.login()
            r = self.c.request(method, p, **kw)
        return r

    def get(self, p: str, **kw):
        r = self._send("GET", p, **kw)
        r.raise_for_status()
        return r.json()

    def post(self, p: str, body: dict | None = None, ok=(200, 201, 202)):
        r = self._send("POST", p, json=body)
        if r.status_code not in ok:
            raise RuntimeError(f"POST {p} -> {r.status_code}: {r.text[:400]}")
        return r.json() if r.content else None

    def put(self, p: str, body: dict):
        r = self._send("PUT", p, json=body)
        if r.status_code != 200:
            raise RuntimeError(f"PUT {p} -> {r.status_code}: {r.text[:400]}")
        return r.json()


# ------------------------------------------------------------------ memory sampler

def _backend_pid(port: int) -> int | None:
    out = subprocess.run(["netstat", "-ano"], capture_output=True, text=True).stdout
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[1].endswith(f":{port}") and parts[3] == "LISTENING":
            return int(parts[4])
    return None


def _win_rss_mb(pid: int) -> float | None:
    out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], capture_output=True, text=True).stdout.strip()
    if not out or "No tasks" in out:
        return None
    mem = out.split('","')[-1].strip('"').replace(" K", "").replace(",", "").replace("\xa0", "")
    try:
        return round(int(mem) / 1024, 1)
    except ValueError:
        return None


def _docker_mem() -> dict[str, float]:
    out = subprocess.run(["docker", "stats", "--no-stream", "--format", "{{.Name}}\t{{.MemUsage}}"], capture_output=True, text=True).stdout
    res = {}
    for line in out.splitlines():
        name, usage = line.split("\t")
        val = usage.split("/")[0].strip()
        num = float("".join(ch for ch in val if ch.isdigit() or ch == "."))
        res[name] = round(num * (1024 if "GiB" in val else 1 if "MiB" in val else 1 / 1024), 1)
    return res


def _px4_rss() -> tuple[int, float]:
    out = subprocess.run(["docker", "exec", "dronematrx_simhost", "sh", "-c", "ps -eo rss,args | grep '[b]in/px4 ' || true"],
                         capture_output=True, text=True).stdout
    rows = [l.split(None, 1) for l in out.splitlines() if l.strip()]
    return len(rows), round(sum(int(r[0]) for r in rows) / 1024, 1)


class Sampler(threading.Thread):
    def __init__(self, path: Path, port: int, period_s: float = 15.0):
        super().__init__(daemon=True)
        self.path, self.port, self.period, self.stop_evt = path, port, period_s, threading.Event()
        self.label = "idle"

    def run(self) -> None:
        new = not self.path.exists()
        with self.path.open("a", newline="") as f:
            w = csv.writer(f)
            if new:
                w.writerow(["utc", "label", "backend_rss_mb", "px4_processes", "px4_rss_mb", "simhost_mb", "db_mb", "nats_mb"])
            while not self.stop_evt.is_set():
                pid = _backend_pid(self.port)
                n, px4 = _px4_rss()
                d = _docker_mem()
                w.writerow([now(), self.label, _win_rss_mb(pid) if pid else None, n, px4, d.get("dronematrx_simhost"), d.get("dronematrx_db"), d.get("dronematrx_nats")])
                f.flush()
                self.stop_evt.wait(self.period)


# ------------------------------------------------------------------ one run

def plan_mission(api: Api, n: int, label: str, half_m: float) -> str:
    m = api.post("/missions", {"name": f"Stress16 {label}", "mission_type": "SURVEY", "execution_mode": "simulation"})
    mid = m["id"]
    api.put(f"/missions/{mid}/wizard/steps/1", {"data": {"template": "survey", "name": f"Stress16 {label}"}})
    api.put(f"/missions/{mid}/wizard/steps/2", {"data": {"source": "drawn", "geometry": aoi(half_m)}})
    api.put(f"/missions/{mid}/wizard/steps/3", {"data": {"altitude_m": 40, "speed_mps": 8, "overlap_pct": 30, "pattern": "lawnmower", "rth_battery_pct": 20, "priority": 2}})
    staged = api.post(f"/simulations/missions/{mid}/fleet", {"drone_count": n})
    api.put(f"/missions/{mid}/wizard/steps/5", {"data": {"min_battery_pct": 30, "max_tasks_per_drone": 15}})
    cbba = api.post(f"/missions/{mid}/cbba/allocate")
    return mid, staged, cbba


def wait_state(api: Api, sid: str, states: tuple[str, ...], timeout_s: float, period: float = 3.0) -> dict:
    t0 = time.time()
    while time.time() - t0 < timeout_s:
        s = api.get(f"/simulations/{sid}")
        if s["state"] in states:
            return s
        time.sleep(period)
    raise TimeoutError(f"session {sid} not in {states} after {timeout_s} s (last {s['state']})")


def telemetry_metrics(engine, drone_ids: list[str], start: str, end: str) -> dict:
    with engine.connect() as c:
        rows = c.execute(text("""
            SELECT drone_id::text AS d, timestamp, lat, lon, alt FROM drone_telemetry
            WHERE drone_id = ANY(CAST(:ids AS uuid[])) AND timestamp BETWEEN :s AND :e ORDER BY timestamp"""),
                         {"ids": drone_ids, "s": start, "e": end}).mappings().all()
    per: dict[str, list] = {d: [] for d in drone_ids}
    for r in rows:
        per[r["d"]].append(r)
    rates = {}
    for d, rs in per.items():
        if len(rs) > 1:
            span = (rs[-1]["timestamp"] - rs[0]["timestamp"]).total_seconds()
            rates[d] = round((len(rs) - 1) / span, 3) if span > 0 else None
        else:
            rates[d] = None
    # min pairwise separation of airborne drones, per whole second
    by_sec: dict[int, dict[str, tuple]] = {}
    for r in rows:
        if r["alt"] is not None and r["alt"] > 5:
            by_sec.setdefault(int(r["timestamp"].timestamp()), {})[r["d"]] = (r["lat"], r["lon"], r["alt"])
    min_sep, at = math.inf, None
    for sec, pos in by_sec.items():
        for (a, pa), (b, pb) in itertools.combinations(pos.items(), 2):
            dist = math.hypot(hav(pa[:2], pb[:2]), pa[2] - pb[2])
            if dist < min_sep:
                min_sep, at = dist, sec
    return {"rows": len(rows), "rate_hz_per_drone": rates, "min_rate_hz": min((v for v in rates.values() if v), default=None),
            "min_separation_m": None if min_sep == math.inf else round(min_sep, 2),
            "min_separation_at": datetime.fromtimestamp(at, timezone.utc).isoformat() if at else None,
            "airborne_seconds_sampled": len(by_sec)}


def one_run(api: Api, engine, n: int, label: str, inject: list[dict], half_m: float, max_run_s: float, layers: int = 1) -> dict:
    out: dict = {"label": label, "drones": n, "physics": "sih", "altitude_layers": layers, "started_utc": now(), "inject": inject}
    t = time.perf_counter()
    mid, staged, cbba = plan_mission(api, n, label, half_m)
    out["mission_id"] = mid
    out["cbba"] = {k: cbba.get(k) for k in ("converged", "iterations", "task_count", "assigned_count", "unassigned_count", "elapsed_ms") if k in cbba} if isinstance(cbba, dict) else None
    out["min_launch_separation_m"] = staged.get("min_separation_m")
    sess = api.post("/simulations", {"mission_id": mid, "physics": "sih", "dem_source": "flat", "speed": 1.0, "seed": 42,
                                    "altitude_layers": layers})
    sid = sess["id"]
    out["session_id"] = sid
    api.post(f"/simulations/{sid}/world/generate")
    pf = api.post(f"/simulations/{sid}/preflight")
    out["preflight"] = {c["code"]: c["passed"] for c in pf.get("checks", [])} if isinstance(pf, dict) else pf
    if isinstance(pf, dict) and not pf.get("passed", True):
        raise RuntimeError(f"preflight failed: {[c for c in pf['checks'] if not c['passed']]}")
    out["planning_s"] = round(time.perf_counter() - t, 1)
    t_start = time.perf_counter()
    api.post(f"/simulations/{sid}/start")
    running = wait_state(api, sid, ("running", "failed", "aborted", "completed"), 600)
    out["startup_to_running_s"] = round(time.perf_counter() - t_start, 1)
    if running["state"] != "running":
        out["final_state"] = running["state"]
        out["error"] = running.get("error") or running.get("failure_reason")
        return out
    run_started = now()
    drones = running.get("instances") or running.get("drones") or []
    uins = [d.get("uin") for d in drones]
    drone_ids = [d.get("drone_id") for d in drones]
    out["instances_running"] = sum(1 for d in drones if d.get("state") in ("ready", "running", "flying", "active"))

    # failure injection on a schedule (seconds after RUNNING)
    injected = []
    t_run = time.perf_counter()
    pending = sorted(inject, key=lambda x: x["at_s"])
    final = None
    while time.perf_counter() - t_run < max_run_s:
        el = time.perf_counter() - t_run
        while pending and el >= pending[0]["at_s"]:
            spec = pending.pop(0)
            target = drones[spec["drone_index"]]
            sent = time.perf_counter()
            api.post(f"/simulations/{sid}/failures", {"type": spec["type"], "drone_id": target["drone_id"], "params": spec.get("params", {})})
            injected.append({**spec, "uin": target.get("uin"), "drone_id": target["drone_id"], "sent_at_s": round(sent - t_run, 2), "sent_utc": now()})
        s = api.get(f"/simulations/{sid}")
        if s["state"] in ("completed", "aborted", "failed", "stopped"):
            final = s
            break
        time.sleep(3)
    if final is None:
        api.post(f"/simulations/{sid}/stop")
        final = wait_state(api, sid, ("completed", "aborted", "failed", "stopped"), 120)
        out["stopped_by_harness_after_s"] = max_run_s
    out["run_s"] = round(time.perf_counter() - t_run, 1)
    out["final_state"] = final["state"]
    run_ended = now()

    events = api.get(f"/simulations/{sid}/events")
    out["event_counts"] = {}
    for e in events:
        out["event_counts"][e["event_type"]] = out["event_counts"].get(e["event_type"], 0) + 1
    realloc = [e for e in events if e["event_type"] == "tasks_reallocated"]
    crashes = [e for e in events if e["event_type"] in ("process_crashed", "drone_unavailable", "failure_injected")]
    out["failure_events"] = [{k: e.get(k) for k in ("event_type", "created_at", "response", "outcome")} for e in crashes]
    out["reallocations"] = []
    for inj in injected:
        sent = datetime.fromisoformat(inj["sent_utc"])
        after = [e for e in realloc if datetime.fromisoformat(e["created_at"]) >= sent]
        first = after[0] if after else None
        out["reallocations"].append({
            "uin": inj["uin"], "type": inj["type"],
            "latency_s": round((datetime.fromisoformat(first["created_at"]) - sent).total_seconds(), 2) if first else None,
            "response": first.get("response") if first else None, "outcome": first.get("outcome") if first else None,
            "moved_tasks": len((first.get("details") or {}).get("moved", {})) if first else None,
        })
    # the report is generated just after the session reaches its terminal state: poll briefly
    for attempt in range(10):
        try:
            rep = api.get(f"/simulations/{sid}/report")
            ts = (rep.get("data") or rep).get("task_summary", {})
            out["tasks"] = {k: ts.get(k) for k in ("total", "assigned", "completed", "failed", "coverage_pct", "planned_coverage_pct")}
            break
        except httpx.HTTPError as exc:
            out["tasks"] = {"error": str(exc)}
            time.sleep(2)
    out["telemetry"] = telemetry_metrics(engine, [d for d in drone_ids if d], run_started, run_ended)
    time.sleep(5)
    procs = httpx.get(f"{SIMHOST}/processes", timeout=10).json()
    out["leftover_px4_processes_after_stop"] = len([p for p in procs.get("px4", []) if sid in json.dumps(p)])
    out["ended_utc"] = now()
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://localhost:8020")
    ap.add_argument("--db", default=os.environ.get("STRESS_DATABASE_URL", "postgresql+psycopg2://dronematrx:dronematrx@localhost:5433/dronematrx_stress"))
    ap.add_argument("--drones", type=int, default=16)
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--half-m", type=float, default=300.0, help="half side of the square AOI")
    ap.add_argument("--max-run-s", type=float, default=900.0)
    ap.add_argument("--altitude-layers", type=int, default=1,
                    help="cruise altitudes 10 m apart (ORCA does not steer PX4-flown drones)")
    ap.add_argument("--soak-minutes", type=float, default=0.0, help="keep starting runs until this much wall time has passed")
    ap.add_argument("--out", default="../documents/sprint10/stress")
    a = ap.parse_args()
    out_dir = Path(a.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    sampler = Sampler(out_dir / f"memory_{stamp}.csv", int(a.api.rsplit(":", 1)[1]))
    sampler.start()
    api = Api(a.api, "operator@dronematrx.com")
    engine = create_engine(a.db)
    inject = [
        {"at_s": 60, "type": "kill", "drone_index": 3},      # PX4 process killed mid-mission -> CBBA re-allocation
        {"at_s": 120, "type": "battery", "drone_index": 9, "params": {"target_pct": 15, "drain_s": 20}},  # low battery -> RTL + re-allocation
    ]
    results, t0, i = [], time.time(), 0
    while True:
        i += 1
        if a.soak_minutes <= 0 and i > a.runs:
            break
        if a.soak_minutes > 0 and (time.time() - t0) / 60 >= a.soak_minutes:
            break
        label = f"{stamp}-{i:02d}"
        sampler.label = label
        print(f"[{now()}] run {i}: starting", flush=True)
        try:
            r = one_run(api, engine, a.drones, label, inject, a.half_m, a.max_run_s, a.altitude_layers)
        except Exception as exc:  # noqa: BLE001 - recorded, the series continues
            r = {"label": label, "error": f"{type(exc).__name__}: {exc}", "ended_utc": now()}
        results.append(r)
        (out_dir / f"run_{label}.json").write_text(json.dumps(r, indent=2, default=str))
        print(f"[{now()}] run {i}: {r.get('final_state')} tasks={r.get('tasks')} realloc={r.get('reallocations')} err={r.get('error')}", flush=True)
        sampler.label = "idle"
        time.sleep(10)
    sampler.stop_evt.set()
    sampler.join(timeout=30)
    (out_dir / f"summary_{stamp}.json").write_text(json.dumps({"runs": results, "wall_minutes": round((time.time() - t0) / 60, 1)}, indent=2, default=str))
    print(f"done: {len(results)} runs in {(time.time() - t0) / 60:.1f} min -> {out_dir}")


if __name__ == "__main__":
    sys.exit(main())
