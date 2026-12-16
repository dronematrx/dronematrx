# Drone MatrX: End-to-End Test Report (Sprint 10.1)

Date: 2026-12-16 · Branch `sprint-9-10`

## 1. Status

| Requirement | Status | Evidence |
|---|---|---|
| Playwright E2E suite for the Sprint 9/10 features | **TESTED**: 8 tests, 8 passed locally in 45.5 s | `e2e/e2e_results.json` |
| Runs in CI on every pull request (and push) | **TESTED**: job `e2e` in `.github/workflows/ci.yml` passed on the push of this branch | §4 |
| CI run under 10 minutes | **TESTED**: e2e job 3 min 8 s in GitHub Actions (Playwright step 39 s) | §4 |

## 2. The suite

`frontend/e2e/sprint910.spec.ts`, configured by `frontend/playwright.ci.config.ts`.

- **Isolated:** its own database (`dronematrx_e2e`, seeded by `backend/scripts/seed_e2e.py` with one user per role and a recorded *simulated* survey), its own API on :8010 and Vite on :5180, and its own NATS durables (`NATS_CONSUMER_TAG=e2e`), so it never touches a developer's running stack.
- **Real stack:** a real FastAPI backend, PostgreSQL + PostGIS + TimescaleDB and NATS JetStream. No API mocks.
- **Serial, one worker:** tests share the seeded organization.
- **Timeouts:** 90 s per test, 9 min for the whole suite; in CI one retry, with traces, screenshots and HTML/JSON reports uploaded as the `e2e-report` artifact.
- **Evidence:** `SHOTS=1` writes the screenshots used in the sprint reports; `RECORD=1` records a video of each test. The videos are kept locally and not pushed.

| # | Test | Sprint | What it proves | Local time |
|---|---|---|---|---|
| 1 | RBAC: navigation, settings tabs and direct URLs follow the role | 9.3 | an observer's menu hides operator-only items (Drone Setup, Auto Mission); opening the Users settings URL directly shows "access denied"; the audit tab is hidden, organization settings are read-only, and chart CSV export is hidden | 4.7 s |
| 2 | Analytics dashboard: KPIs, drill-down, Gantt, table view and per-chart CSV | 9.1 | KPI tiles from the seeded mission (detection precision shown, recall marked n/a); a coverage bar drills down to its missions; chart tooltip; detections table view; the coverage CSV download carries its export header; Gantt zoom; date-range presets (the 7-day real-aircraft view shows 0, as the seed has no hardware flights) | 4.6 s |
| 3 | Settings: organization edit is validated, saved and audited | 9.2 | an invalid e-mail is rejected; a valid edit is saved; the audit log shows `organization_updated` with the changed value, and its CSV export downloads | 3.8 s |
| 4 | Settings: user lifecycle and invitation acceptance | 9.2 / 9.3 | a weak password is rejected; create a user, change their role, deactivate them; invite a user, accept the invitation in a second browser, which lands signed in on `/fleet` with the token removed from the URL | 5.4 s |
| 5 | Settings: plugins, system health | 9.2 | a plugin's secret is shown by name only, never its value; an insecure tile URL is rejected; disable and re-enable a plugin; system health reports the database `ok`; the geofence library map shows the seeded zones | 5.0 s |
| 6 | Notifications: real-time toast under 500 ms, bell count, center, mark all read | 9.4 | 5 mission transitions → a toast for each, matched by mission id; latency from the notification's server timestamp to the toast on screen must be < 500 ms; unread count; notification center; mark all read | 5.2 s |
| 7 | Offline: note queued while offline is synced on reconnect and stored as a mission event | 10.4 | note queued with the browser offline, flushed on reconnect, stored with `offline: true` | 3.5 s |
| 8 | Logout revokes the session and wipes offline data | 9.3 / 10.4 | IndexedDB empty after logout and still empty a second later; the old token is refused (401); a second signed-in browser of the same user is closed (WebSocket 4401) and sent to the login page | 5.2 s |

**Notification latency** (test 6), from `e2e/toast_latency.json`: 7, 8, 10, 11, 11 ms
(p50 10 ms, max 11 ms) on an idle machine. An earlier run on 2026-12-15, during a stress
batch, measured 15–70 ms. The target is under 500 ms.

## 3. Local results

| Run | Result | Time | Notes |
|---|---|---|---|
| 2026-12-16 13:20 UTC (final) | **8 passed** | 45.5 s (47.8 s wall clock including server start) | `SHOTS=1 RECORD=1`; `e2e/e2e_results.json` |
| 2026-12-16 13:15 UTC | 7 passed, 1 failed | 56.4 s | test 8 found a real defect, below |
| 2026-12-15 (under stress-test load) | 8 passed | 1.8 min | |

**Defect found by the suite (fixed):** test 8 found one IndexedDB record left behind
after logout. A write still in flight from the signed-in session could land after the
logout wipe. Fixed in `frontend/src/offline/db.ts` (details in `OFFLINE_TEST_REPORT.md`).
The test now also checks that the stores *stay* empty.

Other defects the suite found while it was being written: the notification-latency test
could time a toast from the previous iteration (timings now carry the mission id), and an
ESLint warning revealed that wrong toast-matching logic.

## 4. Continuous integration

Job `e2e` in `.github/workflows/ci.yml` runs on every push and pull request, next to the
existing `backend`, `hwbridge` and `frontend` jobs:

1. Build the PostGIS + TimescaleDB image from `db/`, start it, and start `nats:2.10-alpine -js`.
2. Python 3.10 and Node 22 with pip and npm caches; `npm ci`; Playwright Chromium.
3. `python scripts/seed_e2e.py`: Alembic upgrade to head, then the seed.
4. `npx playwright test -c playwright.ci.config.ts` (`CI=1`: one retry, HTML and JSON reports).
5. Upload the `e2e-report` artifact (kept 14 days), also on failure.

The job has a 20-minute hard limit; the Playwright global timeout is 9 minutes.

**CI result** (GitHub Actions run 49822221234, push of `c8ab197`, 2026-12-16):

| Job | Result | Time |
|---|---|---|
| `e2e` | **success** | **3 min 8 s** total (14:39:04 → 14:42:12); the Playwright step took 39 s |
| `frontend` (lint, typecheck, unit) | success | 1 min 34 s |
| `hwbridge` | success | 5 min 18 s |
| `backend` | **failure** (step *Tests*) | 7 min 41 s |

e2e job steps: database image build and NATS 41 s, Python setup and pip install 42 s,
Node setup, `npm ci` and Chromium 46 s, migrate and seed 4 s, **Playwright 39 s**,
artifact upload 1 s. The E2E job is well under the 10-minute target.

The `backend` job failure is **not new on this branch**: the same job has failed on every
recorded push since the Sprint 6 branch (`sprint-6`, `main` at `6bb8537`, `sprint-7-8` at
`2247d21`), while the full suite passes locally (560 passed). The job logs need a signed-in
GitHub account, so the failing tests were not identified in this sprint. This is an open
item (see `SPRINT_9_10_PROGRESS.md`).

## 5. Not covered

- **Hardware flights and PX4/Gazebo** are not in the E2E suite (no simulator on CI runners). The 16-drone simulation has its own harness (`SIMULATION_STRESS_REPORT.md`).
- **One browser.** The suite runs on Chromium only; Firefox and WebKit were not run.
- **Service worker.** The suite uses the Vite dev server, where the service worker is off on purpose. The service worker is covered by `scripts/offline-lifecycle.mjs` against a production build (`OFFLINE_TEST_REPORT.md`).
- **Older per-sprint specs** (`sprint4.spec.ts` … `sprint78.spec.ts`, walkthroughs) are evidence-capture scripts for earlier sprints. They are not part of the CI suite.

## 6. How to run it

```bash
cd backend
DATABASE_URL=postgresql+psycopg2://dronematrx:dronematrx@localhost:5433/dronematrx_e2e python scripts/seed_e2e.py
cd ../frontend
npx playwright test -c playwright.ci.config.ts            # starts its own API (:8010) and Vite (:5180)
SHOTS=1 RECORD=1 npx playwright test -c playwright.ci.config.ts   # also screenshots + videos
```
