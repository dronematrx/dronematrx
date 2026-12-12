# Sprint 7 & 8 — Implementation Plan (Phase 0 audit)

Sprint 7 (weeks 13–14): Replay & Reporting. Sprint 8 (weeks 15–16): Perception & Geofence Enforcement.
Status of every item is tracked in [SPRINT_7_8_PROGRESS.md](SPRINT_7_8_PROGRESS.md).

## 1. Existing architecture (as audited)

| Area | What exists | Where |
|---|---|---|
| Backend | FastAPI 0.115, SQLAlchemy 2, Alembic (head `e8a4c2f61b37`), Pydantic 2 | `backend/app` |
| Database | One PostgreSQL 16 + PostGIS + TimescaleDB instance (docker `db`, port 5433). Telemetry is the `drone_telemetry` hypertable (1 Hz, PK drone_id+timestamp) | `models/telemetry.py` |
| Messaging | NATS JetStream `drone.{UIN}.telemetry/state/alert/command`, 24 h retention | `messaging/`, `services/runtime.py` |
| Auth | JWT; roles ADMIN / OPERATOR / OBSERVER / ANALYST; every query scoped by `user.organization_id`; gates `require_admin`, `require_fleet_write`, `require_any_authenticated` | `api/deps.py` |
| Audit | `audit_logs` (user_id, action, resource, resource_id, ip, metadata JSONB) | `models/audit_log.py` |
| Missions | `missions` (AOI, status, `execution_mode` live/simulation, start/end time), `mission_state_history`, CBBA plans, task bundles/assignments | `models/mission*.py` |
| Fleet | `drones` with `simulated` / `hardware` flags (sim vs real is already distinguishable) | `models/drone.py` |
| Geofences | `geofences` (inclusion / exclusion / nfz, polygon, altitude_min/max). Used for planning validation, pre-arm and GOTO path checks — **no runtime monitor** | `services/spatial_validation.py`, `mission_control/prearm.py` |
| Commands | `CommandService` with adapters (Kinematic demo, PX4 SITL bench, ArduPilot hardware via hwbridge), ACK tracking, telemetry confirmation, pilot-override refusal, flight permission | `mission_control/commands.py` |
| Video | MediaMTX 1.9.3: RTSP in, WHEP out, per-path recording + playback API (`:9996`); `video_sources` table with drone link; clock-offset helper | `mission_control/video.py` |
| Detections | `detections` table (mission/drone, label, confidence, bbox, location, review state); providers today: `sim_colour_detector` (simhost) and `test_fixture` | `mission_control/detections.py` |
| Simulation | Gazebo + PX4 SITL (simhost container, has ffmpeg 4.4), `simulation_events`, `simulation_reports` | `services/simulation/` |
| Frontend | React 19, Vite 8, Tailwind 4, Leaflet, zustand; vitest + Playwright | `frontend/src` |

## 2. Gap analysis

| Module | Gap |
|---|---|
| 7.1 Replay | No replay API or UI. Mission↔telemetry link is implicit (telemetry has no mission_id) → derive drones from assignments/commands/detections and the mission time window. No persistent log for warnings/battery/geofence events (NATS keeps only 24 h). |
| 7.2 Reports | Only simulation-session JSON reports. No PDF/CSV, no JSON schema, no async job tracking. |
| 7.3 Storage | No object storage, no storage abstraction, no signed links. |
| 7.4 Clips | DVR playback exists per feed; no clip composition, no ffmpeg on the host, no export jobs. |
| 8.1 ONNX | No inference code, no onnxruntime, no model files in the repo. No companion-computer code exists (detections come from the simhost colour detector). |
| 8.2 Model mgmt | Nothing. |
| 8.3 Geofence runtime | No 1 Hz monitor, no grace period, no automatic RTH. Command service requires a human `User`. |
| 8.4 Landing sites | Nothing (no registry, no recovery policy). Link-loss today = comms fallback + FC onboard failsafe only. |

## 3. Decisions

* **One new event table, not a second event system.** `flight_events` is the persistent runtime safety log (geofence breach / RTH / recovery / battery / link loss). Replay and reports *merge* it with the existing sources: `mission_state_history`, `drone_commands`, `detections`, `simulation_events`. Every row carries `source` = simulation | hardware | demo.
* **Storage abstraction** `app/services/storage`: `ObjectStorage` interface with `MinioStorage` (default) and `LocalStorage` (tests / offline). Keys: `{organization_id}/{mission_id}/{report_or_export_id}/{file}`.
* **Signed links are backend-signed (HMAC-SHA256), not MinIO presigned URLs.** MinIO stays on 127.0.0.1 with server-side credentials; the backend verifies signature, 7-day expiry (expired → 403), organization, then streams the object and writes an audit row for every attempt.
* **Jobs**: report/export jobs run in a worker thread pool, state + progress persisted in `mission_reports` / `media_exports`; the UI polls.
* **JSON schema**: Pydantic models define the export; the JSON Schema is generated from them and every export is validated before upload.
* **PDF**: reportlab; coverage map drawn as vector graphics from AOI, geofences, trajectories (offline, no map tiles).
* **Video**: ffmpeg from `imageio-ffmpeg` (bundled binary). Inputs are streamed from MediaMTX playback to temp files (never held in memory); PiP layout via `overlay`; progress from `-progress`; cancel = terminate; temp dir always removed.
* **Perception core** `app/services/perception` has no dependency on the web app so the same code runs on the companion computer (`companion/`). Execution providers are probed (TensorRT → CUDA → CPU) and fall back to CPU if a provider fails to initialise.
* **Models**: official `yolov8n.onnx` (Ultralytics release v8.4.0, sha256 `b2bc52f4…89cbd`, AGPL-3.0) kept out of git in `backend/model_store/bundled/`. **No crop-stress model exists** → contract + loader only, status BLOCKED until real weights are supplied.
* **Automatic RTH**: geofence monitor issues RTL through the existing `CommandService` as a `SYSTEM` actor, so the existing safety checks apply (fresh telemetry, airborne, pilot override → refuse, ACK tracking). Hardware drones get *alert only* unless `GEOFENCE_AUTO_RTH_HARDWARE=true` (separately authorised).
* **Recovery**: nearest *feasible* safe site — enabled, available, inside inclusion zones, straight path does not cross exclusion/NFZ, reachable with the battery reserve. None feasible → vehicle failsafe + operator alert.

## 4. File-by-file plan

Backend
* `alembic/versions/f3c7a9d2b501_sprint7_8.py` — flight_events, mission_reports, media_exports, ml_models, safe_landing_sites, recovery_policies.
* `models/sprint7_8.py` — ORM for the above.
* `services/storage/{__init__,base,minio_store,local_store,signing}.py`
* `services/replay/{timeline,sync}.py` — mission dataset assembly, time alignment.
* `services/reports/{schema,collect,pdf,csv_export,jobs}.py`
* `services/exports/{clip,snapshot,jobs}.py`
* `services/flight_events.py` — record + broadcast.
* `services/perception/{providers,contracts,preprocess,postprocess,session,pipeline,validation,registry}.py`
* `services/safety/{geofence_monitor,landing_sites,recovery}.py`
* `api/routes/{replay,reports,files,exports,perception,safety}.py`
* `mission_control/commands.py` — accept a SYSTEM actor (no other behaviour change).

Companion: `companion/run_inference.py` (camera/RTSP → ONNX → detection events → backend ingest).

Frontend
* `pages/ReplayPage.tsx` + `components/replay/*` (transport, timeline, detections, export panel)
* report panel on the mission page; `pages/SettingsPage.tsx` gains tabs: Geofences, Safe Landing Sites, Plugins → Model Management, Recovery policy
* geofence alert banner in mission control; landing-site layer on maps.

## 5. Dependencies (approved 2026-12-11)

`reportlab 5.1`, `minio 7.2`, `onnx 1.23`, `onnxruntime 1.23`, `imageio-ffmpeg 0.8` (ffmpeg 9.0 binary), MinIO container `bitnamilegacy/minio:2025.4.22` (MinIO no longer publishes community images; archived build, dev/test only), `yolov8n.onnx`.

## 6. Risks

| Risk | Mitigation |
|---|---|
| Jetson Nano / Raspberry Pi 4 not available | Benchmarks on the dev laptop labelled PROVISIONAL; device rows NOT TESTED. |
| No crop-stress weights | Interface + contract only; BLOCKED. |
| Real recordings sparse | Clip/replay benchmarks on generated test feeds, labelled synthetic. |
| Automatic RTH on a real aircraft | Off by default for hardware; validated in simulation only. |
| Archived MinIO image | Pinned, localhost-only, documented; swap for a maintained S3 store in production. |
| AGPL YOLOv8 weights | Documented; commercial use needs a licence or a re-trained permissive model. |

## 7. Execution order

0 audit → 1 storage + events + migration → 2 replay API/UI → 3 reports + signed links → 4 clip/snapshot export → 5 perception runtime → 6 model management → 7 geofence monitor + RTH → 8 landing sites + recovery → 9 integration, tests, benchmarks, security review, docs.
