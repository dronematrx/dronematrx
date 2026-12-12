# Sprint 7 & 8 — Test Report

Date: 2026-12-12 · Branch: `sprint-7-8` · Host: Windows 11 laptop, CPU only (no GPU, no Jetson/RPi).

Statuses follow the progress document: a requirement is **TESTED** only where an
automated test or a recorded run below passes.

## 1. Summary

| Suite | Result | Notes |
|---|---|---|
| Backend — full `pytest` suite (all sprints, incl. Gazebo-marked) | **508 passed, 3 failed** of 511 run (515 collected now) | 13 h 24 min wall-clock; the 3 failures are explained in §4 — none are in Sprint 7/8 code |
| Sprint 7 — replay & reports (`test_sprint7_replay_reports.py`) | **17 / 17** | |
| Sprint 7 — clip & snapshot exports (`test_sprint7_exports.py`) | **10 / 10** | cancel test now also asserts no temp directory is left (security F6) |
| Sprint 8 — perception & models (`test_sprint8_perception_models.py`) | **17 / 17** | real YOLOv8n ONNX on CPU |
| Sprint 8 — geofence monitor, sites, policies (`test_sprint8_safety.py`) | **23 / 23** | incl. new cache-invalidation regression (security F5) and worst-case landing-site regression |
| Sprint 8 — **PX4 SITL** geofence breach → RTL (`test_sprint8_sitl_geofence.py`) | **1 / 1** | real PX4 v1.15.4 in Gazebo; see §3 |
| Mission control (`test_mission_control.py`) | **42 / 42** | incl. new live-path recording / empty-recordings regression (F7, F8) |
| Frontend — `tsc --noEmit` | **pass** | |
| Frontend — `eslint .` | **pass** (0 problems) | |
| Frontend — `vitest` | **37 / 37** | incl. `ReplayClock` / 100 ms resync tests |
| Frontend — Playwright evidence spec (`e2e/sprint78.spec.ts`) | **5 / 5** | against the running stack; produces the screenshots and recordings |

## 2. What the Sprint 7/8 tests cover

### Sprint 7
- **Replay (7.1):** dataset assembly from TimescaleDB telemetry and from the
  SITL-track fallback; per-drone interpolation; event and detection timelines on
  one clock; org isolation; missions with no data. Frontend: `ReplayClock`
  speeds (0.25×–16×), seek, pause, and the >100 ms video drift resync rule.
- **Reports (7.2):** background job lifecycle (queued → running → ready/failed);
  JSON validated against the published JSON Schema; four CSV tables; PDF render
  incl. markup-escaping of user text (F1); permission checks.
- **Storage (7.3):** MinIO and local back-ends; signed links valid 7 days;
  expired / tampered link → **403**; cross-org access refused; audit rows.
- **Exports (7.4):** MP4 clip with picture-in-picture at all four positions;
  PNG snapshot; progress reporting; cancel kills ffmpeg and removes the temp
  directory; time-window and permission validation.

### Sprint 8
- **Perception (8.1):** ONNX load, execution-provider fallback to CPU,
  letterbox/NMS, `bus.jpg` sanity at confidence 0.5: 3 persons + the bus (reported as platform class `vehicle`), label contract; crop-stress
  interface returns **BLOCKED**.
- **Model management (8.2):** upload size/type limits, structural validation,
  simulation validation requires a SITL recording (refused otherwise), approval,
  simulation-first deployment (hardware refused unless explicitly allowed),
  per-model thresholds, audit.
- **Geofence enforcement (8.3):** 1 Hz monitor; breach detected on the first tick
  after the telemetry frame; 5 s grace then RTL; breach cleared during grace →
  no command; stale telemetry → `geofence_unverifiable` alert and **never** a
  command; hardware drones alert-only by default; geofence changes invalidate
  the monitor cache; org-filtered status.
- **Landing sites & recovery (8.4):** site CRUD, sites inside exclusion zones
  refused, nearest feasible site (incl. the worst case of a drone inside a no-fly zone: < 100 ms, same reasons as the scalar check); link-loss and low-battery policies (divert to
  site → LAND on arrival, RTL fallback).

## 3. Simulation runs (real PX4, not mocks)

| Run | Result | Evidence |
|---|---|---|
| `test_sprint8_sitl_geofence.py` — PX4 SITL drone hovering at 20 m, 30 m north of home; a 25 m exclusion square is placed around it | breach detected **3.5 ms** after the telemetry frame; grace **5.05 s**; PX4 reported mode **RTL 1.0 s** after the command; drone **left the zone 12.1 s** after the command | `documents/sprint8/evidence/sitl_geofence.json` |
| Live end-to-end through the API and UI (backend, monitor, simhost, browser) | breach flagged **0.69 s** after the zone was created (0.415 s after the position frame); RTH commanded at 6.68 s; RTL accepted at 6.82 s; breach cleared at 17.7 s | `documents/sprint8/evidence/live_geofence_demo.json`, screenshots 07–09, recording `sprint8_live_geofence_breach_auto_rtl.webm` |
| Model simulation validation — YOLOv8n on a SITL camera recording | 12 frames, 13.96 FPS, p95 79.6 ms (CPU); 0 detections (the simulated world contains no COCO objects — this checks the pipeline, not accuracy) | `documents/sprint8/evidence/model_simulation_validation.json` |
| Replay + report on the real SITL mission *E2E Sim 1793107299204* (3 drones, 219 s) | replay loads and plays; report generated in 3.4 s | `documents/sprint7/screenshots/01–08`, `documents/sprint7/evidence/sample_report/` |

The 1 Hz check means the measured grace is "first tick at or after 5 s" — about
5–6 s in practice (5.05 s in the SITL test, about 6 s in the live run).

## 4. Failures and flaky tests (full suite)

| Test | Sprint | Cause | Status |
|---|---|---|---|
| `test_infeasible_task_reported_and_blocks_unless_accepted` | earlier | Timing-sensitive; **passes when re-run alone** | flaky, not caused by this sprint |
| `test_link_loss_triggers_px4_failsafe` | 5/6 (Gazebo) | simhost connection dropped during the 13 h run (contention with other Gazebo tests) | environment |
| `test_real_dem_one_km2_world` | 5 (Gazebo) | terrain tile download failed (network) | environment |

The first full-suite attempt of `test_sprint8_sitl_geofence.py` also failed
("did not leave zone"): the drone hovered over its home point, so RTL brought it
back into the zone. The test now flies the drone away from home first; it passes.

## 5. Not tested

- **Jetson Nano / Raspberry Pi 4** inference — no devices. **NOT TESTED**; no numbers claimed.
- **Crop-stress detection** — **BLOCKED** (no trained model or labelled data).
- **Real aircraft** — no flights. Auto-RTL on hardware is off by default and untested.
- **Link-loss / low-battery policies on PX4 SITL** — unit level only this sprint.
- **Replay video sync on a mission with DVR video** — the 100 ms rule is unit-tested; the real SITL mission used for the replay evidence has no recorded video.

## 6. How to reproduce

```bash
cd backend
venv/Scripts/python -m pytest tests/test_sprint7_replay_reports.py tests/test_sprint7_exports.py \
    tests/test_sprint8_perception_models.py tests/test_sprint8_safety.py tests/test_mission_control.py
# needs the simulation stack (docker compose -f docker-compose.sim.yml up -d):
venv/Scripts/python -m pytest -m gazebo tests/test_sprint8_sitl_geofence.py

cd ../frontend
npx tsc --noEmit && npx eslint . && npx vitest run
npx playwright test -c playwright.sprint78.config.ts   # needs backend + vite running
```
