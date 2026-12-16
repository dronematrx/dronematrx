# Drone MatrX: Sprint 10 Report (Integration Testing and Hardening)

Date: 2026-12-16 · Branch `sprint-9-10` · Builds on Sprint 9 (same branch)
Status labels: NOT STARTED / IN PROGRESS / IMPLEMENTED / TESTED / BLOCKED

Sprint 10 checks the whole platform end to end and under load: a Playwright suite that
runs in CI, a 16-drone simulation stress test with failure injection, a performance pass
(Lighthouse, bundle size, live map, WebSocket batching) and an offline mode. Each area has
its own detailed report in this folder. This document explains what was built and how,
and links them together. Sprint 9 is covered by `documents/sprint9/SPRINT_9_REPORT.md`.

> **Simulation is not hardware.** The 16-drone results come from 16 real PX4 flight
> stacks running PX4's built-in physics (SIH) on one laptop. No real aircraft was flown in
> Sprint 10.

## Contents
1. Summary
2. E2E suite and CI (10.1)
3. 16-drone stress test (10.2)
4. Performance (10.3)
5. Offline mode (10.4)
6. Hardening and security
7. Test results
8. Problems found and fixed
9. Limitations and what was not done
10. Evidence (screenshots, recordings, data)
11. Where the code lives

## 1. Summary

| Item | Status | Result | Detailed report |
|---|---|---|---|
| 10.1 E2E suite + CI | **TESTED** | 8 Playwright tests over the Sprint 9/10 features: 8/8 locally in 45.5 s; CI job `e2e` passed in 3 min 8 s | `E2E_REPORT.md` |
| 10.2 16-drone stress | **TESTED** | 10 consecutive runs 10/10, 480/480 tasks; 60-minute soak 7/7 runs, backend memory flat; kill → CBBA re-allocation 2.15–3.09 s | `SIMULATION_STRESS_REPORT.md` |
| 10.2 ORCA | **TESTED** in the ORCA harness (0 collisions, 50 runs × 16 agents); **not active** on the PX4 SIH flight path | closest pass between PX4 drones 0.54 m: **limitation** | `SIMULATION_STRESS_REPORT.md` §5 |
| 10.3 Performance | **TESTED** | Lighthouse ≥ 91 in every category on 10 pages; initial JS 80.7 KB gzip (was 283 KB); live map 60 fps with 16 drones; telemetry batched every 100 ms | `PERFORMANCE_REPORT.md` |
| 10.4 Offline mode | **TESTED** | service worker, viewed-tile cache, IndexedDB snapshot, store-and-forward sync with idempotency and conflicts; lifecycle test 14/14 | `OFFLINE_TEST_REPORT.md` |
| Security review | **TESTED** | 7 defects found and fixed | `SECURITY_REPORT.md` |

Rules kept throughout: the stack (FastAPI, React, PostgreSQL/PostGIS/TimescaleDB, NATS,
PX4/ArduPilot) is unchanged; CBBA and ORCA were validated, not replaced; there is still
one real-time socket and one event pipeline; and simulated data is always labelled as such.

## 2. E2E suite and CI (10.1)

**What:** `frontend/e2e/sprint910.spec.ts` (8 tests) driven by
`frontend/playwright.ci.config.ts`.

**How it works:**
- The config starts its own backend (:8010) and Vite (:5180) against an isolated database (`dronematrx_e2e`), with its own NATS durables (`NATS_CONSUMER_TAG=e2e`). It never touches a developer's running stack.
- `backend/scripts/seed_e2e.py` migrates and seeds one user per role (admin, operator, analyst, observer) and a recorded *simulated* survey, so analytics have real stored rows to show.
- The tests cover RBAC, the analytics dashboard, the four settings areas, real-time notifications (with latency), offline sync and logout revocation, each through the real UI and API.
- The CI job (`.github/workflows/ci.yml`, job `e2e`) builds the database image, starts NATS, seeds, runs Playwright with one retry and uploads the HTML/JSON report and traces.
- The global timeout is 9 minutes, so a slow run fails rather than eating the 10-minute budget.

**Found by the suite:** a real offline-data leak at logout (§8, defect 9).

## 3. 16-drone stress test (10.2)

**What:** 16 PX4 v1.15.4 instances flying one CBBA-allocated survey through the real
stack (API → simhost → PX4 → NATS → backend → UI). Two failures are injected per run: a
killed PX4 process at +60 s and a forced low battery at +120 s.

**How it works:**
- **PX4 SIH instead of Gazebo** (decision approved 2026-12-15). Gazebo rendering of 16 vehicles does not fit the laptop; SIH runs the same PX4 flight stack with built-in physics. simhost gained a `physics: "sih"` session mode (`sim/simhost/sih.py`); Gazebo remains the reference for up to 8 drones (`SIM_MAX_GAZEBO_INSTANCES`).
- **16 instances needed two simhost fixes:** a patched copy of PX4's `etc` for per-instance MAVLink ports above instance 9, and SIH home coordinates in degrees × 10⁷.
- **Harness:** `backend/scripts/stress16.py` acts as an operator through the public API, records start-up, re-allocation latency, task completion, telemetry rate, separation and leftover processes, and samples memory every 15 s. `backend/scripts/stress_summary.py` re-reads the telemetry for separation and summarises memory.
- **Isolation:** the stress backend runs side by side on :8020 with its own database and NATS durables.

**Results (final code):** 10/10 consecutive runs completed with 48/48 tasks each; the
60-minute soak ran 7/7 more. Kill → re-allocation took 2.15–3.09 s, and no PX4 process
was left after any stop. Backend memory over the soak stayed at 96–100 MB (trend +1.1 MB/h).

**What it took:** ten defects were found and fixed on the way. The most important were:
- re-plan uploads blocked the telemetry handler (the whole fleet went `comm_lost` after every re-allocation);
- a drone could be left in HOLD after a failed upload;
- the RTL fallback for that cascaded when many uploads failed at once;
- CBBA hitting its time limit under load marked flyable tasks as failed;
- a stalled NATS backlog blocked launches.

The full list with tests is in `SIMULATION_STRESS_REPORT.md` §3. The new orchestrator
behaviours are:
- re-plan uploads run in the background, at most 4 at once, with retries and one cool-down round;
- a drone is sent home only when its new route cannot be uploaded at all;
- when CBBA does not converge, survivors keep their routes and the lost drone's tasks go to the nearest, least-loaded survivor;
- an `altitude_layers` session option spreads cruise altitudes.

**Limitation:** ORCA is not in the loop on the PX4 SIH path, so same-layer drones still
cross within a metre in simulation. See §9.

## 4. Performance (10.3)

**How:**
- **Code splitting:** every page route is `React.lazy`, so the entry chunk fell from 283 KB gzip (one 945 kB chunk) to 81 KB gzip.
- **WebSocket batching:** telemetry samples are buffered per organization and sent as one `telemetry_batch` every 100 ms, losslessly, with a bounded buffer. Safety messages, commands and notifications are never batched.
- **Accessibility:** fixes made from the Lighthouse findings are listed in `PERFORMANCE_REPORT.md` §3.
- **Lighthouse:** `frontend/scripts/lighthouse-audit.mjs` (Lighthouse 12.8.2, approved dev dependency) audits the production build signed in.
- **Live map:** `frontend/scripts/map-perf.mjs` measures the live map with the simulated fleet streaming.

**Results:** Lighthouse performance 96–100 and every category ≥ 91 on all 10 audited
pages. The live map ran at 60 fps with 0 long tasks over 60 s with 16 drones.

## 5. Offline mode (10.4)

**How:**
- **Service worker** (`frontend/public/sw.js`, production builds only):
  - navigations are network-first with a cached `index.html` fallback;
  - hashed assets are cache-first;
  - map tiles are cached only when viewed, bounded and evicted oldest first. There is no bulk prefetch, per the OpenStreetMap policy decision.
- **IndexedDB** (`frontend/src/offline/db.ts`, no library): last user profile, a read-only mission snapshot and the queue of offline operations.
- **Store-and-forward** (`offline/sync.ts` → `POST /offline/sync`):
  - field notes and mission renames are queued with a client operation id and their owner, and sent automatically on reconnect;
  - the server (`services/offline_sync.py`) stores each operation id and its result, so replays never apply twice;
  - each operation is re-authorised;
  - an edit against a mission that changed meanwhile becomes a conflict for the user to resolve.
- **Security:** API responses are never cached, and logout wipes IndexedDB and data caches.

**Test:** `frontend/scripts/offline-lifecycle.mjs` serves the build itself and stops that
web server for the offline phase, so "offline" is real. 14/14 checks passed, with sync in
89 ms after reconnect.

## 6. Hardening and security

`SECURITY_REPORT.md` reviews roles and permissions, sessions, tenant isolation, the
audit log, input/output handling and offline security. Sprint 10 added:
- **Session revocation:** open WebSockets are closed (code 4401) on logout, deactivation, role change and deletion, and the browser returns to the login page.
- **Production secrets:** start-up refuses the published development secrets or a JWT secret shorter than 32 characters (`core/config.py`).
- **CSV exports:** formula-safe, with empty cells left empty.
- **Offline writes:** a write still in flight at logout can no longer survive the wipe.

## 7. Test results

Full numbers are in `TEST_REPORT.md`.

| Suite | Result |
|---|---|
| Backend pytest (full, non-Gazebo) | see `TEST_REPORT.md` |
| Sprint 10 backend tests: orchestrator (19), messaging (22), fan-out, config hardening (5), WebSocket revocation | all passed |
| simhost tests (in container) | 35 passed |
| Frontend Vitest | 53 passed |
| TypeScript (`tsc -b`) and ESLint | clean |
| E2E (Playwright CI suite) | 8 passed, 45.5 s |
| Offline lifecycle (production build) | 14/14 |
| Lighthouse | 10 pages, every category ≥ 91 |
| 16-drone stress | 10/10 consecutive + 7/7 soak |

## 8. Problems found and fixed

| # | Problem | Fix |
|---|---|---|
| 1–10 | 16-drone simulation defects (PX4 ports above instance 9, SIH home, NATS backlog, telemetry blocked by re-plans, HOLD after failed upload, RTL cascade, unconverged CBBA, seeded drones taking fleet slots, stop during start-up leaking processes, sleep/token expiry) | see `SIMULATION_STRESS_REPORT.md` §3 |
| 11 | Data written after logout could survive the offline wipe (found by E2E) | token check when the IndexedDB write is created |
| 12 | Accessibility: focusable links in the hidden drawer, mismatched button names, unlabelled select, role-less labels, low contrast | `PERFORMANCE_REPORT.md` §3 |
| 13 | The Lighthouse script audited signed-in pages as `/login` (separate browser context) | persistent default context |
| 14 | The stress harness occasionally read the session report a moment before it was generated (404) | short poll |
| 15 | Open WebSockets survived logout/deactivation; production could start with dev secrets; CSV cells could start formulas | `SECURITY_REPORT.md` §8 |

## 9. Limitations and what was not done

- **ORCA on simulated PX4 flights:** PX4 flies its uploaded route itself. ORCA is validated in its own 16-agent harness but does not steer SITL drones, and the 16-drone runs show same-layer passes under 1 m. The simulated runs are **not evidence of safe separation**. Recommended next steps: colour route crossings into altitude layers, or run ORCA backend-side for SITL as is already done for real drones.
- **One fleet-wide telemetry gap** of 3.2 s was seen in 1 of 17 final runs, right after a large re-plan. It recovered in under a second and was not investigated further.
- **Fallback paths not exercised in the final batch:** the CBBA fallback and the upload cool-down round never triggered in the final runs. They are covered by unit tests only.
- **NATS stream growth:** the `DRONES` stream keeps 24 h of messages and grew by about 130 MB/h during the soak. It should be capped (`max_bytes`) for long unattended use.
- **Measurements on one laptop:** Lighthouse, map frame rate and toast latency were measured locally, not on a deployed server or a weaker operator machine. `vite preview` serves uncompressed files, so the production server must add gzip/brotli.
- **E2E:** Chromium only. The service worker is tested by the lifecycle script, not in CI. PX4/Gazebo are not on CI runners.
- **Offline:** only field notes and renames work offline; unsent operations are discarded on logout; only viewed tiles are cached.
- **No external penetration test or dependency audit** was run.
- **CI `backend` job** fails in GitHub Actions, as it has on every push since Sprint 6, although the suite passes locally. Its log was not readable without a signed-in account; it is an open item.

## 10. Evidence

| Folder | Contents |
|---|---|
| `screenshots/` | `07_offline_note_queued.png`, `08_offline_synced.png` (from the E2E suite) |
| `offline/` | lifecycle results JSON and screenshots `01–06` (online, offline from snapshot, cached map, queued note, synced, after logout) |
| `recordings/` | E2E videos of the offline and logout tests (kept locally, not pushed) |
| `e2e/` | `e2e_results.json` (Playwright JSON), `toast_latency.json` |
| `performance/` | `lighthouse/` (HTML + JSON per page), `map_perf_16_drones.json`, `vite_build_output.txt` |
| `stress/` | `runs10/` (the 10 consecutive runs), `soak60/` (60-minute soak), `orca16_results.json`, and the earlier batches that found the defects (`prefix_runs/`, `fix1_runs/`, `interrupted_runs/`, `runs10_pre_fix/`, `runs10_fix2_partial/`, `runs10_nats_stall/`) |

Sprint 9 screenshots and recordings are in `documents/sprint9/`.

## 11. Where the code lives

| Area | Backend / simulation | Frontend |
|---|---|---|
| E2E + CI | `scripts/seed_e2e.py`, `.github/workflows/ci.yml` (job `e2e`) | `e2e/sprint910.spec.ts`, `playwright.ci.config.ts` |
| Stress | `scripts/stress16.py`, `scripts/stress_summary.py`, `app/services/simulation/orchestrator.py`, `app/services/simulation/fleet.py`, `app/messaging/bus.py`; `sim/simhost/{sih,sitl_manager,session}.py` | `scripts/map-perf.mjs` |
| Performance | `app/websocket/fanout.py` | `router.tsx` (lazy routes), `scripts/lighthouse-audit.mjs` |
| Offline | `app/services/offline_sync.py`, `app/api/routes/offline.py` | `public/sw.js`, `src/offline/{db,sync,registerSW}.ts`, `components/offline/OfflinePanel.tsx` |
| Hardening | `app/core/config.py`, `app/websocket/connection_manager.py`, `app/services/notifications.py`, `app/services/analytics.py` | `telemetry/WebSocketTelemetryProvider.ts` |
| Tests | `tests/test_sim_orchestrator.py`, `test_nats_messaging.py`, `test_sprint10_*.py`, `test_mission_events_ws.py`; `sim/tests/test_stop_during_startup.py` | `src/__tests__/sprint9-10.test.ts` |
