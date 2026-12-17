# Sprint 11 implementation plan: API & documentation

Written before implementation, from an audit of the repository at `dcc3d27` (end of Sprint 10).

## 1. What exists and is reused

| Area | Existing implementation | Sprint 11 use |
|---|---|---|
| Backend | FastAPI app in `backend/app/main.py`, internal unversioned routes in `app/api/routes/` used by the web app | Left unchanged. The public API is a separate sub-application mounted at `/api/v1` |
| Authentication | JWT bearer tokens with `token_version` revocation (`app/api/deps.py`) | Accepted by the public API as they are; API keys are a second credential |
| RBAC | One permission matrix, `app/core/permissions.py` | Same matrix; one new permission, `api_keys.manage` |
| Missions | `MissionService`, `MissionPlanningService` (wizard, CBBA, validation), `MissionStateService` (state machine and guards) | Called by the public endpoints; no second mission model |
| Execution | `SimulationOrchestrator`, `CommandService` | start / pause / resume / cancel |
| Fleet | `mission_control/fleet.py`, `TelemetryStore` (TimescaleDB) | Fleet, health, telemetry endpoints |
| Detections, reports | `mission_control/detections.py`, `reports/jobs.py`, object storage | Filtered listing, media, generation, download |
| Real time | `/ws/telemetry` through `ConnectionManager`; telemetry is batched for 100 ms | Unchanged for the web app. The public stream taps the same source *before* the batching window |
| Rate limiting | `SlidingWindowLimiter` (in process) | Extended with an atomic `take()` |
| Audit log | Append-only `audit_logs` | Key lifecycle, and every action made with a key |

## 2. Findings that shape the design

1. FastAPI 0.115 emits OpenAPI **3.1**. The requirement is 3.0, so the schema is converted and checked.
2. There is no fleet table: an organization owns exactly one fleet. `fleet_id` is the organization id.
3. There is no "paused" mission status. Pause exists as a simulation session state and as a HOLD command.
4. Real aircraft need a human flight permission. The public API must not bypass that, so it refuses to command real aircraft.
5. Mission creation and simulation outcomes have no WebSocket event today. They are projected from the rows that already record them, after commit.
6. SQLAlchemy fires `after_commit` when a savepoint is released. Sprint 9 notifications raised inside a savepoint are therefore pushed before the real commit. This has to be fixed for the event stream and for notifications.
7. The CI `backend` job has failed since Sprint 6. It is reproduced in a Linux container as part of the regression work.

## 3. Work breakdown

| # | Step | Depends on | Main files |
|---|---|---|---|
| 1 | API key model, migration, service | – | `models/sprint11.py`, `alembic/versions/`, `services/api_keys.py` |
| 2 | Public API: authentication, limits, errors, OpenAPI 3.0 | 1 | `api/v1/` |
| 3 | Mission, fleet, detection, report and key endpoints | 2 | `api/v1/*.py` |
| 4 | WebSocket API and event projection | 1 | `websocket/public_stream.py`, `services/public_events.py` |
| 5 | Tests, latency benchmark | 2–4 | `backend/tests/test_sprint11_*.py`, `backend/scripts/bench_stream.py` |
| 6 | Settings → API Keys page | 3 | `frontend/src/components/settings/ApiKeysSettings.tsx` |
| 7 | Documentation portal (Docusaurus): developer guide and operator handbook | 3, 4 | `docs-site/` |
| 8 | Screenshots and recordings from the running application | 6 | `frontend/e2e/handbook.spec.ts` |
| 9 | CI: schema drift, documentation build, quick start on a clean runner | 7 | `.github/workflows/ci.yml` |
| 10 | Regression and reports | all | `documents/sprint11/` |

## 4. Risks

| Risk | Handling |
|---|---|
| The public API drifts from its documentation | The reference is generated from the live schema, and a test fails if the committed schema differs |
| A leaked API key | Hashed at rest, shown once, never ADMIN, expiry, revocation closes open sockets |
| A slow WebSocket client delays others | Per-client bounded queue and its own writer task |
| Publishing the documentation is an outward-facing action | A manual GitHub Pages workflow is prepared; the repository owner decides when to run it |
