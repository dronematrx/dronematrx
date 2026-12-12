# Sprint 7 & 8 — Progress

Status labels: **NOT STARTED** · **IN PROGRESS** · **IMPLEMENTED** (code done, not
fully verified) · **TESTED** (automated tests and/or a recorded run pass) ·
**BLOCKED** (cannot be done with what is available; reason given).

Last updated: 2026-12-12.

## Sprint 7 — Replay & Reporting

| Item | Requirement | Status | Evidence |
|---|---|---|---|
| 7.1 | Replay: map tracks + events + detections on one clock | **TESTED** | `tests/test_sprint7_replay_reports.py`; replay of the real PX4 SITL mission *E2E Sim 1793107299204* (219 s, 3 drones) — `sprint7/screenshots/01–04`, `sprint7/recordings/sprint7_replay_walkthrough.webm` |
| 7.1 | Video kept within 100 ms of the clock | **TESTED** (logic) | `ReplayClock` / `needsResync` unit tests (`frontend/src/__tests__/replay.test.ts`); the player re-seeks on drift > 100 ms. No recorded DVR video exists for the real SITL mission, so the on-screen Δ readout was not exercised end-to-end on that mission. |
| 7.1 | SITL missions without persisted telemetry | **TESTED** | Fallback to `simulation_drone_instances.track` (216 / 216 / 45 points over 219 s), labelled `track_source: sitl_track` |
| 7.2 | PDF / JSON / CSV reports, background job, JSON schema | **TESTED** | 17 tests; real report generated from the SITL mission in 3.4 s — `sprint7/screenshots/06`, artefacts in `sprint7/evidence/` |
| 7.2 | < 90 s for a large mission | **TESTED** | `SPRINT_7_8_BENCHMARK_REPORT.md` (10 drones × 1 h, seeded) |
| 7.3 | MinIO storage, signed 7-day links, expired → 403, org isolation, audit | **TESTED** | MinIO container (`bitnamilegacy/minio:2025.4.22`, localhost only); signing / expiry / cross-org tests |
| 7.4 | MP4 clip with picture-in-picture, PNG snapshot, progress, cancel | **TESTED** | `tests/test_sprint7_exports.py` (10, synthetic test feeds); 5-minute clip + cancel latency in the benchmark report |

## Sprint 8 — Perception & Geofence Enforcement

| Item | Requirement | Status | Evidence |
|---|---|---|---|
| 8.1 | ONNX YOLOv8n inference with execution-provider fallback | **TESTED** (laptop CPU) | 17 tests; `bus.jpg` sanity at confidence 0.5: 3 persons + the bus (reported as platform class `vehicle`); live inference on the SIM-01 SITL camera over RTSP after deployment |
| 8.1 | Jetson Nano / Raspberry Pi 4 benchmarks | **NOT TESTED** | No devices available. `companion/run_inference.py --target jetson` falls back to CPU correctly on the laptop; no device numbers are claimed. |
| 8.1 | Crop-stress classification | **BLOCKED** | No trained model or labelled dataset. Interface and label contract only (`perception/crop_stress.py`); the UI shows BLOCKED. |
| 8.2 | Model upload, structural validation, simulation validation, approval, simulation-first deployment, per-model thresholds | **TESTED** | Tests + real run: YOLOv8n validated on 12 frames of a SITL camera recording (13.96 FPS, p95 79.6 ms, CPU), approved, deployed to SIM-01/02; worker running — `sprint8/evidence/model_simulation_validation.json`, `sprint8/screenshots/02b` |
| 8.3 | 1 Hz geofence monitor, breach < 1 s, 5 s grace, then RTL | **TESTED** | 22 unit/API tests; **PX4 SITL** test `test_sprint8_sitl_geofence.py` (PX4 v1.15.4 enters RTL and leaves the zone); **live run through the API**: breach 0.69 s after the zone appeared (0.415 s from the position frame), RTL accepted at 6.82 s — `sprint8/evidence/live_geofence_demo.json`, `sprint8/screenshots/07–09`, `sprint8/recordings/sprint8_live_geofence_breach_auto_rtl.webm` |
| 8.3 | Stale telemetry: alert, never command | **TESTED** | unit tests (`geofence_unverifiable`, no command) |
| 8.3 | Real aircraft | **IMPLEMENTED** (alert-only by default) | `GEOFENCE_AUTO_RTH_HARDWARE=false`; auto-RTL on hardware is untested and off unless explicitly enabled |
| 8.3 | UI alert + event log | **TESTED** | `SafetyAlerts` banner in Mission Control (grace → commanding → accepted), `flight_events` + `/safety/events` |
| 8.4 | Safe landing sites CRUD, zone guard, nearest feasible < 100 ms | **TESTED** | tests + benchmark (1 000 sites, 21 zones): worst case 8.5 ms after the fix below |
| 8.4 | Link-loss and low-battery policies | **TESTED** (simulation, unit level) | monitor tests: divert to site, LAND on arrival, RTL fallback; not flown on PX4 SITL in this sprint |

## Fixes found while producing the evidence

| Finding | Fix |
|---|---|
| A newly created geofence could take up to 5 s to be enforced (monitor zone cache) | Geofence create / update / delete / import now invalidate the monitor cache; regression test added. Live re-run: breach flagged 0.69 s after the zone appeared (was 3.63 s). |
| `GET /video/feeds/{id}/recordings` returned 500 for a path that never recorded | Uses the 400-tolerant helper; returns an empty list. |
| Turning recording on for an already-live path did nothing (MediaMTX keeps the starting `all_others` config) | The backend kicks the RTSP publisher so it re-publishes under the per-path config; regression test added. This also affected Sprint 6 DVR on live feeds. |
| Landing-site selection took 135 ms (> 100 ms target) when the drone was inside a no-fly zone: every path crossed it, so all 1 000 sites needed a geometry check (found by the benchmark) | Vectorised, chunked geometry checks with identical reasons; worst case 8.5 ms; regression test added. |
| Export temp directory left behind after cancel on Windows | ffmpeg is always reaped before cleanup; cleanup retries and logs (security F6). |
| Report PDF interpreted markup in user text (local file embed) | XML-escaped (security report F1). |

## Known limitations

- Jetson / Raspberry Pi: NOT TESTED. Crop stress: BLOCKED.
- Flight footage and flight tests are PX4 SITL in Gazebo; no real aircraft were flown.
- In headless browser capture, WebRTC video tiles did not connect until the relay advertised the machine's current LAN IP (`MEDIAMTX_WEBRTC_HOSTS`); the recordings were made before that change.
- A new zone appears on the Mission Control map a few seconds after its alert (map layer refresh interval).
- YOLOv8n weights are AGPL-3.0: commercial use needs a licence or a permissively licensed model.
