# Drone MatrX: Sprint 11 Report (API and Documentation)

Date: 2026-12-18 · Branch `sprint-11` · Builds on Sprint 10
Acceptance labels: PASS / FAIL / BLOCKED

> **Simulation is not hardware.** Every flight in this report was flown by simulated drones (PX4 software
> in Gazebo, or the built-in kinematic demo drones). No real aircraft was flown.

## Contents
1. Summary
2. Files created and changed
3. REST endpoints
4. WebSocket events
5. Authentication and security
6. OpenAPI and Swagger UI
7. Documentation site
8. Operator handbook
9. Screenshots and recordings
10. Database migration
11. Test results
12. Latency
13. Problems found and fixed
14. Known limitations and open points
15. Acceptance checklist

## 1. Summary

| Part | What was built |
|---|---|
| REST API | 31 versioned operations under `/api/v1` for missions, fleet, drones, detections, reports and API keys |
| WebSocket API | `/api/v1/stream`: live telemetry and 16 kinds of events, with subscriptions by mission or drone |
| API keys | Create, rotate, revoke and expire; a page in Settings |
| Developer documentation | Docusaurus site with setup, architecture, generated API reference, WebSocket, deployment and contribution guides |
| Operator handbook | 8 chapters in plain language with 33 annotated screenshots of the running application |
| CI | New jobs for the documentation and for the getting-started commands on a clean machine |

**How it fits the existing system.** The web application keeps its internal routes. The public API is a separate
FastAPI application mounted at `/api/v1` inside the same server, so it has its own error format and its own OpenAPI
document. Its endpoints call the services that already existed for planning, state changes, simulation, reports and
detections. No second mission model, login system or telemetry pipeline was added.

## 2. Files created and changed

| Area | Created |
|---|---|
| REST API | `backend/app/api/v1/` (authentication, errors, schemas, endpoints, OpenAPI 3.0 conversion) |
| WebSocket | `backend/app/websocket/public_stream.py`, `backend/app/services/public_events.py`, `backend/app/db/after_commit.py` |
| API keys | `backend/app/models/sprint11.py`, `backend/app/services/api_keys.py`, migration `c9e2a7b4d611` |
| Scripts | `backend/scripts/export_openapi.py`, `bench_stream.py`, `verify_public_api.py` |
| Web application | `frontend/src/components/settings/ApiKeysSettings.tsx`, `frontend/src/api/apiKeys.ts` |
| Documentation | `docs-site/` |
| Tests | `backend/tests/test_sprint11_*.py`, `frontend/src/__tests__/sprint11.test.ts`, `frontend/e2e/sprint11.spec.ts`, `handbook.spec.ts` |
| CI | `.github/workflows/docs.yml` (manual publishing) |

Changed: `backend/app/main.py`, `core/config.py`, `core/permissions.py`, `core/rate_limit.py`, `services/notifications.py`,
`services/simulation/orchestrator.py`, `services/telemetry/manager.py`, `websocket/connection_manager.py`; the settings page,
login page and API client of the web application; `.github/workflows/ci.yml`, `docker-compose.yml`, `render.yaml`,
`README.md` and both `.env.example` files.

## 3. REST endpoints

All paths start with `/api/v1`. "All" means Administrator, Operator, Analyst and Observer.

| Operation | Purpose | Roles |
|---|---|---|
| `POST /missions` | Create a mission | Operator |
| `GET /missions` | List missions | All |
| `GET /missions/{id}` | Get a mission | All |
| `PATCH /missions/{id}` | Change its configuration | Operator |
| `POST /missions/{id}/plan` | Divide the work and run the safety checks | Operator |
| `POST /missions/{id}/start` | Start | Operator |
| `POST /missions/{id}/pause` | Pause | Operator |
| `POST /missions/{id}/resume` | Resume | Operator |
| `POST /missions/{id}/cancel` | Cancel | Operator |
| `GET /missions/{id}/status` | Live progress | All |
| `GET /missions/{id}/events` | Recorded events | All |
| `GET /fleet` | Fleet summary | All |
| `GET /fleet/health` | Fleet health | All |
| `GET /drones` | List drones | All |
| `GET /drones/{id}` | Get a drone | All |
| `GET /drones/{id}/telemetry` | Latest telemetry | All |
| `GET /drones/{id}/telemetry/history` | Recorded telemetry | All |
| `GET /detections` | List detections, with filters | All |
| `GET /detections/{id}` | Get a detection | All |
| `GET /detections/{id}/media` | Its image | All |
| `POST /missions/{id}/reports` | Generate a report | Analyst, Operator |
| `GET /missions/{id}/reports` | Reports of a mission | All |
| `GET /reports` | List reports | All |
| `GET /reports/{id}` | Get a report | All |
| `GET /reports/{id}/download` | Download as PDF, JSON or CSV | Analyst, Operator |
| `GET /me` | Who is calling | Any credential |
| `POST /api-keys` | Create a key | Administrator (signed in) |
| `GET /api-keys` | List keys | Administrator (signed in) |
| `GET /api-keys/{id}` | Get a key | Administrator (signed in) |
| `DELETE /api-keys/{id}` | Revoke a key | Administrator (signed in) |
| `POST /api-keys/{id}/rotate` | Replace a key | Administrator (signed in) |

Administrators may do everything in the table. Answers always have one of three shapes: `{"data": …}`,
`{"data": […], "pagination": …}` or `{"error": {"code", "message", "details", "request_id"}}`.

Three design decisions follow from the existing system:

- **Fleet.** An organization owns exactly one fleet, so the fleet id is the organization id.
- **Pause.** "Paused" is not a mission status. It is reported as `execution_state` in the live status.
- **Real aircraft.** A mission with a real aircraft cannot be started, paused or cancelled through the API. It answers
  `409 HUMAN_APPROVAL_REQUIRED`, because a person with a safety pilot must release such a flight.

## 4. WebSocket events

Connect to `/api/v1/stream` with the key in a header, or as the first message (browsers). Then subscribe to
`telemetry`, `events` or both, for the whole fleet, one mission or one drone.

Every event has the same fields: `seq`, `subscriptions`, `type`, `emitted_at`, `fleet_id`, `event`, `id`, `occurred_at`,
`mission_id`, `drone_id`, `severity`, `message`, `source`, `data`.

| Group | Events |
|---|---|
| Mission | `mission.created`, `mission.status_changed`, `mission.started`, `mission.paused`, `mission.resumed`, `mission.completed`, `mission.cancelled`, `mission.failed` |
| Drone | `drone.connected`, `drone.disconnected`, `drone.alert`, `battery.warning` |
| Safety | `geofence.violation`, `geofence.response`, `geofence.cleared` |
| Detection | `detection.created` |

**How it works.** Events are derived from database rows and sent only after the commit, so nobody hears about a change
that was rolled back. Each client has its own queue and writer, so a slow client cannot delay the others; when its queue
is full it is disconnected. The server sends a ping every 20 seconds and closes a silent connection after 45 seconds.
After a lost connection, a client reads what it missed from `GET /missions/{id}/events?after=…`.

Full description: `docs-site/docs/developer/websocket.md`.

## 5. Authentication and security

| Topic | Implementation |
|---|---|
| Credentials | API key, or the login token of a signed-in user |
| Storage | Only a SHA-256 hash of the key. The key is shown once |
| Rights | A key has the role Operator, Analyst or Observer, never Administrator, and never more rights than its owner has now |
| Key management | Only a signed-in administrator. A key cannot manage keys |
| Revoking | Takes effect at once; open WebSocket connections are closed with code 4401 |
| Separation | Data of another organization answers 404 |
| Rate limits per minute | 120 per credential, 600 per organization, 20 for costly operations, 30 refused credentials per address |
| Audit log | Creating, rotating and revoking keys, and every change made with a key |

## 6. OpenAPI and Swagger UI

| What | Where |
|---|---|
| Swagger UI | `http://localhost:8000/api/v1/docs` |
| OpenAPI 3.0.3 document | `http://localhost:8000/api/v1/openapi.json`, and `docs-site/openapi.json` in the repository |

In Swagger UI, press **Authorize** and paste a key. After a change of the API run `python scripts/export_openapi.py` in
`backend/`; CI fails if the file in the repository is out of date. Swagger UI loads its scripts from a public CDN, so the
page needs internet access.

## 7. Documentation site

Source: `docs-site/` (Docusaurus 3.10). To read it on your computer:

```bash
docker compose --profile docs up -d --build docs   # http://localhost:3001
cd docs-site && npm ci && npm start                # or with Node.js
```

- The API reference is generated from the OpenAPI document, so it cannot describe an endpoint that does not exist.
- The program listings are the files in `docs-site/examples`. All four were run against a live server.
- The build fails on a broken link or a missing image.
- **Publishing.** The workflow **Publish documentation** puts the site on GitHub Pages. It starts only by hand, because
  publishing makes the pages public. It has not been run.

## 8. Operator handbook

Source: `docs-site/docs/handbook/`; on the site under **Operator handbook**. Chapters: Introduction, Mission planning,
Simulation, Live flight operations, Mission replay, Reports, Settings and permissions, Troubleshooting.

It explains every abbreviation, and the numbers in the pictures match numbered points in the text. Flying a real drone is
described without pictures, because that needs a real drone.

## 9. Screenshots and recordings

`screenshots/` holds 33 pictures taken by `frontend/e2e/handbook.spec.ts` from the running application during a real
simulated flight with three drones. The users are called "Demo Operator" and so on. No password or key is visible.

| Required picture | File |
|---|---|
| Login and dashboard | `01-login`, `02-fleet-overview` |
| Fleet overview | `02-fleet-overview`, `22-mission-control` |
| Mission wizard | `05` to `10b`, `11-no-fly-zone-conflict` |
| Geofence configuration | `12-geofences` |
| Simulation execution | `18` to `20`, `26-simulation-report` |
| Live telemetry dashboard | `20-simulation-running`, `22-mission-control`, `23-drone-commands` |
| Mission event timeline | `21-simulation-events` |
| Replay | `27-replay`, `28-replay-event` |
| Reports page | `29-report-generated`, `30-reports` |
| Settings and permissions | `13` to `17` |

`recordings/` holds six videos of the same runs. They stay on the local computer and are not in Git.

## 10. Database migration

`c9e2a7b4d611` adds one table, `api_keys`. Nothing existing is changed. Upgrade, downgrade and upgrade again were tested
on a separate database. An existing installation needs:

```bash
cd backend
alembic upgrade head
```

## 11. Test results

| Test | Result |
|---|---|
| Sprint 11 backend tests (API keys, REST, stream) and the simulation orchestrator tests | 98 passed (one failed at first because of a mistake in the test; fixed, and its file passes 20 of 20) |
| Full backend suite, Linux container | 633 passed, 22 skipped, 2 failed. Both failures were new tests and are fixed; the full suite then passed in CI |
| Hardware bridge tests | 33 passed, 9 skipped (they need the ArduPilot simulator) |
| Web application: types, lint, unit tests | clean; 58 passed |
| Browser tests for API keys | 3 passed |
| Complete workflow through the API with a simulated flight (`verify_public_api.py`) | 31 of 31 operations called, 18 of 18 tasks flown, pause and resume, report downloaded, revoked key closed the stream |
| Example programs | `quickstart.py`, `simulate.py` (10 of 10 tasks, PDF saved), `stream.py` and `stream-browser.js` ran |
| Documentation build | passed, no broken links |
| Handbook run (real simulated flight) | 6 of 6 scenarios |
| CI, commit `3716325`: `backend` (full suite) | passed, 7 min 6 s |
| CI: `hwbridge`, `frontend` | passed |
| CI: `e2e` (browser tests of Sprints 9 to 11) | passed, 2 min 41 s |
| CI: `docs` (builds the documentation container and opens four pages) | passed |
| CI: `quickstart` (runs the commands of the getting-started page on a clean machine) | passed, 1 min 58 s |

Evidence: `verification/workflow_simulated_flight.json`, `performance/`.

## 12. Latency

Target: less than 100 ms. Measured with `backend/scripts/bench_stream.py` for 60 seconds, 6 demo drones. Server, database
and clients ran in Linux containers on one laptop, so network delay is not included.

| Milliseconds | 20 clients: 99 % | 20 clients: maximum | 80 clients: 99 % | 80 clients: maximum |
|---|---|---|---|---|
| Telemetry, from sending to receiving | 6.7 | 10.5 | 17.3 | 31.3 |
| Events, from sending to receiving | 10.4 | 11.4 | 25.4 | 28.5 |
| From a REST request to its event | 47.5 | 48.4 | 47.0 | 50.0 |
| From the drone's measurement to receiving | 44.1 | 60.9 | 93.8 | **130.6** |

The stream itself stays far below 100 ms. Measured from the drone's own time stamp, 99 % of the messages are below 100 ms
with 80 clients, but single messages were slower. No message was lost and no connection was dropped.

## 13. Problems found and fixed

| Problem | Since | Fix |
|---|---|---|
| The login page showed the demo accounts and their password in production builds | earlier sprint | Shown only in development, or when switched on explicitly |
| The Render deployment would not have started: two required secrets were missing | earlier sprint | `render.yaml` generates them |
| Notifications could be sent before the database change was final | Sprint 9 | Sent only after the real commit |
| Pausing a simulation that cannot pause gave an internal error (500) | Sprint 5 | Clear answer: `409 PAUSE_NOT_SUPPORTED` |
| The CI job `backend` had failed since Sprint 6. One test used the development database, which is empty in CI | Sprint 5 | The test uses the test database. Failing tests are now listed on the CI page |
| The quick-start example failed when the fullest batteries belonged to drones without a camera | Sprint 11 | The example offers all connected drones; the planner chooses |

## 14. Known limitations and open points

- **One server process.** Rate limits and stream connections live in memory. Several processes would need a shared store.
- **Faster simulator cannot pause.** PX4's built-in physics (`sih`) has no pause; Gazebo has.
- **Real aircraft** were not tested. The API refuses to command them by design.
- **Detections** appear without pictures of real finds: the demo drones have no camera.
- **No search** on the documentation site.
- **Video** is not part of the public API.
- **Documentation container on this laptop.** Its build was interrupted when the system disk was full. The same image is
  built and checked in CI.

Left for the owner to do:

1. Run `alembic upgrade head` on existing databases.
2. Run the workflow **Publish documentation** to make the site public, after switching on GitHub Pages.

## 15. Acceptance checklist

| Requirement | Result |
|---|---|
| Versioned REST API for missions, fleet, detections, reports and keys | PASS |
| OpenAPI 3.0 document and Swagger UI | PASS |
| API keys: create, revoke, rotate, expire, roles | PASS |
| Uniform errors, pagination, rate limiting, audit log | PASS |
| WebSocket telemetry and mission events with subscriptions | PASS |
| Heartbeat, reconnection, closing on revoked keys | PASS |
| Stream latency below 100 ms, measured | PASS on one computer; not measured over a real network |
| Developer documentation, complete and matching the implementation | PASS |
| Setup works on a clean machine | PASS (CI job `quickstart`) |
| Documentation hosted and accessible | Local: PASS. Public: BLOCKED until the owner runs the publishing workflow |
| Operator handbook with real annotated screenshots | PASS |
| Earlier sprints still work (regression) | PASS (all CI jobs) |
