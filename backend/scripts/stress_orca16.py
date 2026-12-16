"""Sprint 10.2: ORCA with 16 drones (the Sprint 4 solver, unchanged).

ORCA runs in the backend fleet runtime (kinematic simulator, 10 Hz), not inside PX4
missions. This stress test runs the same OrcaSimulation used by /orca/simulate with
16 agents on every scenario family x N seeds and records separation, conflicts,
solver time and arrival. Results are simulated kinematics, not flight evidence.

    python scripts/stress_orca16.py --seeds 10 --out ../documents/sprint10/stress
"""
from __future__ import annotations

import argparse
import json
import random
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services.orca.models import OrcaParams  # noqa: E402
from app.services.orca.scenarios import FAMILIES, circle_swap, converging, crossing_streams, head_on_lanes, random_box  # noqa: E402
from app.services.orca.simulation import OrcaSimulation  # noqa: E402

BUILDERS = {"circle_swap": circle_swap, "crossing_streams": crossing_streams, "converging": converging, "random_box": random_box,
            "head_on_lanes": head_on_lanes}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--agents", type=int, default=16)
    ap.add_argument("--seeds", type=int, default=10)
    ap.add_argument("--max-time-s", type=float, default=240.0)
    ap.add_argument("--out", default="../documents/sprint10/stress")
    a = ap.parse_args()
    params = OrcaParams()
    hard_min = 2 * params.agent_radius_m  # bodies touching
    rows = []
    for fam in FAMILIES:
        for seed in range(a.seeds):
            rng = random.Random(2026_10 * 1000 + seed)
            agents = BUILDERS[fam](rng, a.agents) if fam != "random_box" else random_box(rng, a.agents, size=320.0)
            t = time.perf_counter()
            sim = OrcaSimulation(agents, params)
            rep = sim.run(a.max_time_s).summary()
            rep.update({"family": fam, "seed": seed, "wall_s": round(time.perf_counter() - t, 2)})
            rows.append(rep)
            print(f"{fam:17s} seed {seed}: min sep {rep['min_separation_m']:.2f} m, collisions {rep['collision_violations']}, "
                  f"arrived {rep['arrived']}/{rep['agents']}, step p95 {rep['step_ms_p95']} ms", flush=True)
    summary = {
        "agents": a.agents, "runs": len(rows), "params": params.__dict__ if hasattr(params, "__dict__") else str(params),
        "hard_contact_distance_m": hard_min,
        "min_separation_m": min(r["min_separation_m"] for r in rows),
        "collision_violations_total": sum(r["collision_violations"] for r in rows),
        "envelope_breaches_total": sum(r["envelope_breaches"] for r in rows),
        "runs_all_arrived": sum(1 for r in rows if r["arrived"] == r["agents"]),
        "step_ms_p95_max": max(r["step_ms_p95"] for r in rows),
        "step_ms_avg_mean": round(statistics.fmean(r["step_ms_avg"] for r in rows), 4),
        "by_family": {f: {"min_sep_m": min(r["min_separation_m"] for r in rows if r["family"] == f),
                          "collisions": sum(r["collision_violations"] for r in rows if r["family"] == f),
                          "all_arrived_runs": sum(1 for r in rows if r["family"] == f and r["arrived"] == r["agents"])} for f in FAMILIES},
    }
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "orca16_results.json").write_text(json.dumps({"summary": summary, "runs": rows}, indent=2, default=str))
    print(json.dumps(summary, indent=2, default=str))


if __name__ == "__main__":
    main()
