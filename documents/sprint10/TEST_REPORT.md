# Drone MatrX: Sprint 9 & 10 Test Report

Date: 2026-12-16 · Branch `sprint-9-10` · All runs on the final code unless stated.
Machine: Windows 11 laptop. PostgreSQL 16 + PostGIS + TimescaleDB on :5433 and NATS
JetStream in Docker; simhost container for the simulation tests.

## 1. Summary

| Suite | Command | Result | Time |
|---|---|---|---|
| Backend (full, non-Gazebo) | `pytest -m "not gazebo"` in `backend/` | **560 passed**, 19 deselected (Gazebo), 0 failed | 16 min 40 s |
| simhost (in the container) | `pytest tests` in `/opt/simhost` | **35 passed** | 6.6 s |
| Hardware bridge | `pytest hwbridge/tests` | **33 passed**, 9 skipped (need ArduPilot SITL) | 56 min 26 s |
| Frontend unit (Vitest) | `npx vitest run` | **53 passed** (6 files) | 2.2 s |
| TypeScript | `npx tsc -b` | clean | |
| ESLint | `npx eslint src e2e scripts` | clean | |
| E2E (Playwright CI suite) | `npx playwright test -c playwright.ci.config.ts` | **8 passed** | 45.5 s |
| Offline lifecycle (production build) | `node scripts/offline-lifecycle.mjs` | **14/14** | 21 s |
| Lighthouse (10 pages) | `node scripts/lighthouse-audit.mjs` | every category ≥ 91 | |
| 16-drone stress, 10 consecutive runs | `scripts/stress16.py --runs 10` | **10/10 completed, 480/480 tasks** | 100.5 min |
| 16-drone soak, 60 min | `scripts/stress16.py --soak-minutes 60` | **7/7 completed**, backend memory flat | 67.5 min |
| ORCA harness, 16 agents | `scripts/stress_orca16.py` | 50 runs, **0 collisions** | |

**Gazebo tests (19, marker `gazebo`) were not run** in this final pass. They need the
Gazebo world in simhost, and the simhost was in SIH mode for the stress test. The last
Gazebo-backed results are in the Sprint 5–8 reports. The CI runners skip them too.

## 2. Backend

Full non-Gazebo suite: **560 passed** (541 at the previous full run on 2026-12-15; the
19 new tests came with the Sprint 10.2 fixes and the hardening work).

Sprint 9/10 test files:

| File | Covers |
|---|---|
| `test_sprint9_settings_rbac.py` | permission matrix, route-inventory test (every non-public route has an auth dependency), user lifecycle, invitations, append-only audit, scoping, export, plugins, health |
| `test_sprint9_analytics_notifications.py` | KPI values against the database, filters, each chart, CSV (incl. formula-safe cells), org isolation, notification producers/scoping/read state/after-commit delivery, offline sync idempotency/conflicts/re-authorisation |
| `test_sprint10_fanout.py` | org-scoped fan-out, telemetry batching, bounded buffer |
| `test_sprint10_config_hardening.py` (5) | production refuses dev secrets and short JWT secrets |
| `test_mission_events_ws.py` | mission events and notifications on the socket; logout and deactivation close the user's open sockets |
| `test_sim_orchestrator.py` (19) | CBBA launch, re-allocation, altitude layers, background re-plans, retries, RTL fallback, congested re-plan recovery, upload concurrency bound, unconverged-CBBA fallback, seeded drones not displacing the SIM fleet |
| `test_nats_messaging.py` (22) | JetStream topology, durables, redelivery, replay; tagged consumers start fresh |

**Observation:** in the full run one teardown (`test_auth.py::test_login_unknown_email`)
took 301 s. It did not reproduce when `test_auth.py` ran alone (about 2 s per teardown).
The suite still passed. The likely cause is a background thread left by an earlier test
holding up the application shutdown; it was not investigated further.

**Hardware bridge:** 33 passed and 9 skipped (the skips need an ArduPilot SITL, which was not running). The run took 56 min 26 s locally; why it is that slow was not investigated. CI runs the same suite in its `hwbridge` job.

## 2a. Continuous integration (GitHub Actions, push of `c8ab197`)

| Job | Result |
|---|---|
| `e2e` | success, 3 min 8 s |
| `frontend` | success |
| `hwbridge` | success |
| `backend` | **failure**: the step *Tests* fails in CI as it has on every push since the Sprint 6 branch; it passes locally. The log needs a signed-in GitHub account and was not read, so this stays an open item. |

## 3. Simulation

- **simhost:** 35 passed in the container. This includes `test_stop_during_startup.py`: a stop during start-up is not retried and leaves nothing running, while a genuine start-up hang is still retried once.
- **16-drone stress and soak:** `SIMULATION_STRESS_REPORT.md`. These are simulation results (PX4 SIH), not hardware evidence.

## 4. Frontend

- **Vitest, 53 tests:** 16 of them are Sprint 9/10 (`src/__tests__/sprint9-10.test.ts`): date-range presets, chart axis helpers, permission check, query strings, offline sync queue, notification store.
- **E2E, 8 tests:** `E2E_REPORT.md`. The final run passed 8/8. The run before it failed 1 test, which exposed a real defect (data written after logout), now fixed.
- **Offline lifecycle, 14 steps:** `OFFLINE_TEST_REPORT.md`.
- **Lighthouse and live-map performance:** `PERFORMANCE_REPORT.md`.

## 5. Defects found by testing in this pass

| Found by | Defect | Fixed |
|---|---|---|
| 16-drone stress | 10 simulation/orchestration defects | yes (`SIMULATION_STRESS_REPORT.md` §3) |
| E2E logout test | offline data written after logout survived the wipe | yes |
| Lighthouse | 7 accessibility issues | yes |
| Lighthouse run itself | audit script audited signed-in pages as `/login` | yes |
| Stress harness | report read before it was generated (404) | yes |

## 6. Not tested

- Real aircraft (no hardware flight in Sprint 9/10).
- Gazebo-backed tests in this final pass (see §1).
- Firefox/WebKit; a deployed server; a weaker operator PC.
- External penetration test and dependency audit.
