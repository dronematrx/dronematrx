# Drone MatrX: 16-Drone Simulation Stress Report (Sprint 10.2)

Date: 2026-12-16 · Branch `sprint-9-10`

> **Everything in this report is simulation.** The 16 drones are real PX4 v1.15.4
> flight stacks running PX4's built-in physics (SIH) inside the `dronematrx_simhost`
> container, with no Gazebo. No hardware was flown. Simulated separation, battery and
> radio behaviour are not evidence of how real aircraft behave.

## 1. Status

| Requirement (10.2) | Status | Evidence |
|---|---|---|
| 16 drones in one mission through the real stack (API → simhost → PX4 → NATS → backend → UI) | **TESTED** | `stress/runs10/` |
| CBBA re-allocation on failure | **TESTED**: 20 of 20 injected failures re-allocated, kill in 2.15–3.09 s | §4 |
| Failure injection (process kill, forced low battery) | **TESTED** | §4 |
| 10 consecutive runs | **TESTED**: 10 of 10 completed, 480 of 480 tasks (plus 7 of 7 in the soak) | §4 |
| 60-minute memory test | **TESTED**: 7 runs in 67.5 min, backend memory flat (+1.1 MB/h) | §6, `stress/soak60/` |
| ORCA collision avoidance at 16 agents | **TESTED** in the ORCA harness (0 collisions in 50 runs). **Not active on the PX4 SIH flight path** (§5) | `stress/orca16_results.json` |
| Separation between PX4 drones | **LIMITATION**: closest pass 0.86 m in the batch, 0.54 m in the soak (§5) | `stress/runs10/summary.md` |

## 2. Set-up

| Item | Value |
|---|---|
| Machine | Windows 11 laptop, 15 GB RAM; Docker Desktop (WSL 2) with an 8 GB VM |
| Simulator | `dronematrx_simhost`: PX4 v1.15.4 SITL, `PX4_SIMULATOR=sihsim`, airframe 10040 (SIH quadrotor), 16 instances |
| Backend under test | a separate uvicorn on :8020 with its own database (`dronematrx_stress`) and its own NATS durables (`NATS_CONSUMER_TAG=stress`), so the developer stack on :8000 was not touched |
| Mission | 600 m × 600 m survey AOI, 48 lane tasks, CBBA allocation over 16 drones, cruise altitude 40 m in 4 layers (40/50/60/70 m, `altitude_layers=4`) |
| Failures injected | at RUNNING + 60 s: drone index 3 (SIM-04) PX4 process killed (`SIGKILL`); at + 120 s: drone index 9 (SIM-10) battery forced to 15 % over 20 s |
| Harness | `backend/scripts/stress16.py` drives the API like an operator (wizard → staging → CBBA → session → world → preflight → start → inject → wait → report). A sampler thread records memory every 15 s. `backend/scripts/stress_summary.py` re-reads the telemetry for separation and summarises memory |

## 3. What had to be fixed to fly 16 drones

PX4 SIH at 16 instances, and a fleet that large going through the backend, found these
defects. Each was fixed and covered by a test before the final batch.

| # | Symptom | Cause | Fix |
|---|---|---|---|
| 1 | Instances 10–15 never became ready | PX4 v1.15 `px4-rc.mavlink` sends the API link of every instance above 9 to one shared port (14549) | simhost starts PX4 with a patched copy of `etc` (`sitl_manager.patched_etc`): per-instance ports for all 16 |
| 2 | SIH drones spawned near 0°, 0° | `SIH_LOC_LAT0/LON0` are INT32 parameters in degrees × 10⁷ | `sih.py` sends `round(lat·1e7)` |
| 3 | "Mission is not ready to launch" (telemetry stale) | the stress backend's NATS durables carried a backlog (≈120 k pending, ≈15 k unacked) from an earlier process and stalled | tagged durables start at `DeliverPolicy.NEW` and are **recreated on every start** (`bus.py`); test `test_tagged_consumer_starts_fresh_on_every_start` |
| 4 | After every re-allocation the **whole fleet** went `comm_lost` (26 per run) | the HOLD → upload → MISSION round for ~13 drones (7–15 s) was awaited inside the NATS handler, so all telemetry queued behind it | re-plan uploads run in the background (`_apply_replan`); comm_lost per run 26 → 0; test `test_replan_uploads_do_not_block_telemetry` |
| 5 | A drone stayed in HOLD for the rest of the run (44/48 tasks) | one MAVLink step of the re-plan upload timed out and was not retried | each upload is retried (3 attempts); if it still fails the drone returns to launch and its tasks are re-allocated |
| 6 | One run finished 13/48: drones sent home one after another | 13 simultaneous uploads saturated the simhost links, every upload failed and fix 5 sent each drone home in turn | at most 4 re-plan uploads at once; failed uploads get a second round after a 5 s cool-down before any RTL; tests `test_congested_replan_recovers_without_sending_drones_home`, `test_replan_upload_concurrency_is_bounded` |
| 7 | One run finished 40/48 | under start-up load CBBA hit its 5 s limit after 5 iterations; its partial result left 24 tasks unassigned (most already on survivors' routes) and they were marked failed | when CBBA does not converge, survivors keep their routes and the lost drone's tasks go to the nearest, least-loaded survivor (event detail `fallback: true`); test `test_unconverged_cbba_keeps_routes_and_hands_out_lost_tasks` |
| 8 | Only 14 of 16 slots flew tasks | seeded test drones (`E2E-SIM-01`, …) sort before `SIM-01` and took two slots | the provisioned `SIM-01…16` fleet is always used first; test `test_seeded_simulated_drones_do_not_displace_the_sim_fleet` |
| 9 | Stopping a session during start-up was retried and left 16 PX4 processes running | the start-up retry did not know an operator had stopped it | `stop_requested` flag in simhost; `sim/tests/test_stop_during_startup.py` |
| 10 | The overnight batch died | the laptop slept and the harness's token expired | harness signs in again on 401; a keep-awake helper ran during the batches |

**The earlier batches are kept as evidence** and are not counted as the 10 consecutive
runs: `prefix_runs/`, `fix1_runs/`, `interrupted_runs/`, `runs10_pre_fix/`,
`runs10_fix2_partial/`, `runs10_nats_stall/`. Note that before fix 8 those batches flew
**14** drones with tasks, not 16.

## 4. The 10 consecutive runs (final code)

`stress/runs10/`: run files `run_20261216_154342-01…10.json`, `memory_*.csv`,
`summary.md`/`summary.json`, harness log `console.log`. The batch started 10:13:44 UTC
and ended 11:54:03 UTC (100.5 min).

| Run | State | Tasks | Start-up s | Flight s | Kill → re-alloc s | Battery → re-alloc s | comm_lost | Left mission | Closest pass m (pair, alt) | Passes < 5 m | PX4 left after stop |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 01 | completed | 48/48 | 177.3 | 427.0 | 2.26 | 17.41 | 0 | 0 | 1.48 (SIM-02/06, 50 m) | 7 | 0 |
| 02 | completed | 48/48 | 171.2 | 436.8 | 2.56 | 17.44 | 0 | 2 | 0.89 (SIM-01/13, 40 m) | 8 | 0 |
| 03 | completed | 48/48 | 159.0 | 409.9 | 3.09 | 17.07 | 0 | 0 | 1.11 (SIM-10/15, 50 m) | 8 | 0 |
| 04 | completed | 48/48 | 174.3 | 429.9 | 2.31 | 17.37 | 0 | 0 | 0.86 (SIM-01/13, 40 m) | 10 | 0 |
| 05 | completed | 48/48 | 156.0 | 421.5 | 2.30 | 17.06 | 0 | 0 | 2.03 (SIM-11/16, 59 m) | 6 | 0 |
| 06 | completed | 48/48 | 152.7 | 418.5 | 2.33 | 17.27 | 0 | 1 | 0.94 (SIM-11/15, 60 m) | 13 | 0 |
| 07 | completed | 48/48 | 152.8 | 435.5 | 2.26 | 17.17 | 0 | 2 | 1.54 (SIM-10/15, 50 m) | 9 | 0 |
| 08 | completed | 48/48 | 152.7 | 423.2 | 2.15 | 17.57 | 0 | 0 | 1.23 (SIM-03/07, 60 m) | 8 | 0 |
| 09 | completed | 48/48 | 152.6 | 441.6 | 2.41 | 17.58 | 0 | 0 | 2.37 (SIM-06/07, 50 m) | 7 | 0 |
| 10 | completed | 48/48 | 149.8 | 388.1 | 2.42 | 16.81 | 0 | 0 | 1.01 (SIM-11/16, 60 m) | 11 | 0 |

Totals and ranges (min / median / max):

- **Completion:** 10/10 runs completed; 480/480 tasks; coverage 100 % in every run; 16 PX4 instances in every run.
- **Start-up** (session start → RUNNING, includes launching 16 PX4 processes): 149.8 / 154.4 / 177.3 s.
- **Kill → CBBA re-allocation decision:** 2.15 / 2.32 / 3.09 s. The 2 s is mostly the time to *detect* the dead process; CBBA moved 18–28 assignments across 15 drones each time.
- **Battery injection → re-allocation:** 16.81 / 17.32 / 17.58 s. The battery is drained over 20 s and re-allocation starts when it crosses the 20 % reserve, so most of this is the simulated drain, not processing time.
- **Telemetry:** the slowest drone in each run delivered 1.68–1.83 samples/s into TimescaleDB (simhost publishes PX4 telemetry at 2 Hz).
- **Other drones leaving the mission:** 5 times in 10 runs a PX4 instance switched to LAND or RTL by itself (PX4 messages "Preflight Fail: Battery unhealthy" / "Failsafe activated" at take-off). Each was detected and its tasks were re-allocated; every run still finished 48/48.
- **Cleanup:** 0 PX4 processes left after every stop.
- **Fallback paths not exercised:** in the final batch no re-plan upload failed and CBBA always converged (23 iterations at planning), so fixes 5–7 were not triggered. They are covered by the unit tests named in §3. In the earlier batches the upload retries (fix 5) were seen running; the concurrency limit, cool-down round and CBBA fallback (fixes 6 and 7) have so far been verified only by unit tests.

## 5. Separation and ORCA (limitation)

**ORCA harness (`stress/orca16_results.json`):** 16 agents, 50 runs across five
scenario families (circle swap, crossing streams, converging, random box, head-on
lanes). Result: **0 collisions** (hard contact < 2 m), minimum separation **5.654 m**,
24 short breaches of the 6 m soft envelope, 48 of 50 runs with every agent arriving, ORCA
step time p95 ≤ 4.25 ms. This validates the ORCA algorithm at 16 agents. It is the same
`app/services/orca` code; it was not replaced.

**PX4 SIH flights:** ORCA is **not in the loop** on the PX4 SIH flight path. Since
Sprint 5 PX4 flies its uploaded mission itself, and the backend does not steer it in real
time. CBBA routes are built per drone without deconfliction, so drones on the same
altitude layer can cross. SIH has no collision model, so drones pass through each other
rather than crashing.

| Configuration | Closest pass |
|---|---|
| One altitude layer (`prefix_runs/trial_single_layer`) | 0.45 m |
| Four layers, 10 m apart (final batch) | 0.86–2.37 m per run; 6–13 passes under 5 m per run |
| Four layers, 10 m apart (soak) | 0.54–1.40 m per run; 7–14 passes under 5 m per run |

Every close pass in the final batch is between two drones **on the same layer** (the
altitudes in the table match). Layers reduce conflicts but do not prevent them.

**Recommendation (not done in this sprint):** assign layers by colouring the route
crossing graph (drones whose routes cross get different layers), or run ORCA on the
backend side for SITL as already done for real drones (Sprint 6, `orca` runtime). Until
then, the simulated 16-drone mission must not be read as evidence of safe separation.

## 6. 60-minute memory test

`stress/soak60/`: the harness keeps starting full 16-drone runs (same mission and
failure injections) until 60 minutes have passed. It ran **7 runs in 67.5 min**
(11:54–13:01 UTC), straight after the 10-run batch on the same backend process, so the
backend had been up for about 3 h 20 min by the end.

| Run | State | Tasks | Start-up s | Kill → re-alloc s | Battery → re-alloc s | comm_lost | Left mission | Closest pass m | PX4 left |
|---|---|---|---|---|---|---|---|---|---|
| 01 | completed | 48/48 | 159.1 | 2.32 | 17.48 | 0 | 0 | 0.54 | 0 |
| 02 | completed | 48/48 | 149.7 | 2.28 | 17.39 | 0 | 1 | 0.68 | 0 |
| 03 | completed | 48/48 | 146.7 | 2.57 | 17.17 | 14 | 2 | 1.40 | 0 |
| 04 | completed | 48/48 | 149.7 | 2.37 | 17.22 | 0 | 0 | 1.16 | 0 |
| 05 | completed | 48/48 | 146.5 | 2.22 | 17.18 | 0 | 1 | 0.54 | 0 |
| 06 | completed | 48/48 | 149.6 | 2.24 | 17.07 | 0 | 0 | 1.06 | 0 |
| 07 | completed | 48/48 | 156.3 | 2.44 | 17.08 | 0 | 1 | 0.59 | 0 |

Memory over the soak (`soak60/memory_20261216_172416.csv`, 231 samples):

| Process / container | Start | End | Max | Median |
|---|---|---|---|---|
| Backend RSS (MB) | 97.8 | 97.2 | 99.5 | 97.9 |
| PX4 total RSS (MB) | 0 | 0 | 304.4 | 284.8 |
| simhost container (MB) | 221.3 | 226.6 | 360.4 | 322.4 |
| Database container (MB) | 259.8 | 264.1 | 308.0 | 262.8 |
| NATS container (MB) | 893.0 | 1041.4 | 1055.7 | 966.3 |

**Result: no backend memory growth.** The backend's linear trend is +1.1 MB/h (start
97.8 MB, end 97.2 MB, range 96.1–99.5 MB). simhost and the database return to their
baseline between runs. NATS keeps growing by about 130 MB/h because of the 24 h stream
retention (see §7).

**One fleet-wide telemetry gap (soak run 3).** At 12:17:05, about 5 s after the kill
re-allocation, the orchestrator saw no telemetry from 14 drones for 3.2 s. All 14 were
restored within 0.6 s, the re-planned routes were then accepted by 14/14 drones, and the run
finished 48/48. It happened once in the 17 final-code runs (10 + 7). The likely cause is
the 14 parallel re-plan upload threads competing with telemetry handling in the same
backend process. It is recorded here and not hidden; it was not investigated further in
this sprint. In the same run PX4 itself switched SIM-01 to RTL right after the kill, and its
tasks were re-allocated.

Across the 17 final-code runs (10-run batch + soak): **17/17 completed, 816/816 tasks**,
kill → re-allocation 2.15–3.09 s, 0 PX4 processes left after any stop.

## 7. Memory during the 10-run batch

From `runs10/memory_20261216_154342.csv` (343 samples, 15 s apart, 10:13–11:54 UTC):

| Process / container | Start | End | Max | Median |
|---|---|---|---|---|
| Backend RSS (MB) | 147.4 | 97.8 | 165.8 | 98.5 |
| PX4 processes (count) | 0 | 0 | 16 | 15 |
| PX4 total RSS (MB) | 0 | 0 | 304.2 | 285.0 |
| simhost container (MB) | 217.8 | 221.3 | 356.2 | 318.4 |
| Database container (MB) | 241.5 | 261.8 | 297.9 | 260.4 |
| NATS container (MB) | 672.1 | 893.5 | 896.4 | 771.3 |

The backend's memory fell and then stayed flat (linear trend −50 MB/h over the batch,
driven by the start-up peak). simhost returned to its starting level after every run.
NATS grew by about 220 MB because the `DRONES` stream keeps 24 h of messages (stream
`max_age`). That is retention, not a leak, but the stream size should be capped
(`max_bytes`) before long unattended operation.

## 8. How to reproduce

```bash
# simhost with 16 instances (docker-compose.sim.yml defaults SIM_MAX_INSTANCES=16)
docker compose -f docker-compose.sim.yml up -d simhost
# side-by-side backend on its own database and NATS durables
DATABASE_URL=postgresql+psycopg2://dronematrx:dronematrx@localhost:5433/dronematrx_stress \
NATS_CONSUMER_TAG=stress PERCEPTION_WORKER_ENABLED=false \
  venv/Scripts/python -m uvicorn app.main:app --port 8020
# 10 consecutive runs, then the summary
venv/Scripts/python scripts/stress16.py --api http://localhost:8020 --runs 10 --altitude-layers 4 --out ../documents/sprint10/stress/runs10
venv/Scripts/python scripts/stress_summary.py --runs-dir ../documents/sprint10/stress/runs10
# 60-minute soak
venv/Scripts/python scripts/stress16.py --api http://localhost:8020 --soak-minutes 60 --altitude-layers 4 --out ../documents/sprint10/stress/soak60
```
