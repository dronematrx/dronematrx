# Drone MatrX: Sprint 9 Report (Analytics, Settings, RBAC, Notifications)

Date: 2026-12-15 · Branch `sprint-9-10` · Builds on Sprint 7/8 (`sprint-7-8`)
Status labels: NOT STARTED / IN PROGRESS / IMPLEMENTED / TESTED / BLOCKED

Sprint 9 turns the platform's stored records into an analytics dashboard, gives administrators the settings pages they were missing, puts every permission in one matrix enforced by the server, and adds real-time notifications. Sprint 10 (integration testing and hardening) has its own report in `documents/sprint10/SPRINT_10_REPORT.md`. The plan and audit both sprints started from is `SPRINT_9_10_IMPLEMENTATION_PLAN.md` in this folder.

## Contents
1. Summary
2. Analytics dashboard (9.1)
3. Settings (9.2)
4. Roles and permissions (9.3)
5. Notifications (9.4)
6. How it fits together (data model and APIs)
7. Test results
8. Problems found and fixed
9. Limitations and what was not done
10. Screenshot walkthrough
11. How to run it
12. Where the code lives

## 1. Summary

| Item | Status | Short description |
|---|---|---|
| 9.1 Analytics dashboard | TESTED | 9 KPI tiles, 4 charts (coverage with drill-down, detections by class, battery, mission Gantt), date range picker, data-source filter, table view and CSV export for every chart |
| 9.2 Settings | TESTED | Organization, Users & Roles (create, invite, role, deactivate, activity), Geofence library, Plugin registry, System health, Audit log |
| 9.3 Complete RBAC | TESTED | one permission matrix on the server, route inventory test, frontend route/tab/menu guards, denied attempts audited, token revocation, login rate limits |
| 9.4 Notifications | TESTED | persisted per organization with per-user read state; delivered on the existing WebSocket after the database commit; toasts measured at **7–11 ms** from commit to screen (15–70 ms while a stress test loaded the machine) (target < 500 ms); notification center with filters, mark read, archive |

Rules kept throughout:
- **No synthetic analytics.** Every figure comes from stored missions, telemetry, detections and flight events, split by source (simulation / hardware / demo).
- **Confidence is never shown as accuracy.** Detection accuracy uses operator review only.
- **One real-time channel.** Notifications ride the existing `/ws/telemetry` socket. No second socket and no polling loop were added.

## 2. Analytics dashboard (9.1)

The *Analyse* page opens on a new **Overview** tab. The Sprint 4 telemetry and message-bus views are kept as the second and third tabs.

### 2.1 Filters
- **Date range:** presets 7 days, 30 days, 90 days and 1 year, plus a custom from/to with validation (the end must be after the start; at most 2 years). The bucket (day / week / month) is suggested from the range length and can be changed.
- **Data source:** All, Simulation, Hardware or Demo. Every KPI tile also shows the split under its value (e.g. "16 demo · 2 sim").
- Buckets are computed by PostgreSQL in the **organization's time zone** (Settings → Organization), so a "day" matches the operator's day.

### 2.2 KPI tiles

| Tile | Definition (also shown as the tile's tooltip) |
|---|---|
| Missions / Completed / Aborted | missions created in the range, by final state |
| Flight hours, Distance | from consecutive telemetry samples < 10 s apart with both samples above 1 m; simulated runs without telemetry use their recorded track (never both) |
| Drones active / registered | drones with telemetry in the last 15 minutes / all registered drones |
| Detections | count, split into accepted, rejected and pending review |
| Reviewed precision | accepted ÷ reviewed (operator labels). **Recall is shown as "n/a"**: the platform does not record missed objects, so it cannot be computed honestly |
| Avg charge now | current state of charge. PX4/ArduPilot do not report battery *state of health*, so the tile shows charge, low-battery events and charge cycles instead, and says so |

### 2.3 Charts
All charts are hand-written SVG; no chart library was added. They share one theme (`components/charts/theme.ts`) with a four-hue categorical palette checked with a colour-vision-deficiency validator (worst adjacent pair ΔE 11.1 under simulated CVD, 21.1 normal vision, both above the targets). Each chart has a hover tooltip, a legend when there are several series, a **Table** toggle (the same data as an accessible table) and a **CSV** button.

| Chart | What it shows | Interaction |
|---|---|---|
| Area covered | km² of mission area (AOI) completed per bucket, stacked per drone using the drone's coverage share in the CBBA plan | click a bar → list of the missions in that bucket (drill-down) |
| Detections by class | stacked accepted / rejected / not reviewed per class; per-model table; confidence histogram labelled "model confidence distribution (not accuracy)" | hover |
| Battery (state of charge) | fleet average over time, optional single-drone comparison; list of low-battery and recovery events | drone selector |
| Mission timeline | Gantt of missions per drone with event markers (geofence, battery, link) | zoom buttons and Ctrl+wheel, drag to pan, click a bar to open the mission |

CSV files: one per chart, with a header comment carrying the range, bucket, source and units. Cells that a spreadsheet would run as a formula are neutralised (see the security report).

## 3. Settings (9.2)

Settings tabs are filtered by permission. An operator, for example, never sees Users or Audit log.

| Tab | What it does |
|---|---|
| **Organization** | name, description, contact e-mail/phone, address, time zone (IANA list), preferences (units, date format, map style, telemetry refresh rate) and operational defaults (altitude, speed, overlap, low-battery warning, require pre-flight checklist), each range-checked on the server; logo upload (PNG/JPEG/WebP ≤ 512 KB, no SVG). Validated on the server; every change audited with before/after values. |
| **Users & Roles** | list with role, status and last login; create a user with a password, or **invite** by e-mail (one-time link, 7-day expiry, shown once to copy); change role; deactivate/reactivate; delete (refused if the user owns records that must be kept: deactivate instead). Per-user activity panel from the audit log. Guards: you cannot change your own role or status, and the last active admin cannot be removed. |
| **Geofences** | the Sprint 8 editor, now a settings tab: draw polygons/rectangles, set type (inclusion / NFZ / exclusion) and ceiling, enable/disable, import and export GeoJSON/KML. |
| **Plugins** | registry of the platform's integrations: PX4 simulation host, MediaMTX, object storage, NATS, hardware bridge, ONNX perception, map tiles. Each can be enabled/disabled (where that is safe), configured (validated) and **tested** (a live check with the result and last success/error stored). Secrets are never stored or shown; the card says only whether the server's environment variable is set. Disabling the simulation plugin blocks new simulation sessions. |
| **Models**, **Safe landing & recovery** | unchanged from Sprints 7/8 |
| **System health** | API, database, NATS, Redis (reported "not used"), WebSocket, object storage, simulation host, video relay, background workers and UAV links. Each shows a status, message, check time and last success. A background monitor re-checks every 30 s and raises a notification when a component goes down, degrades or recovers. |
| **Audit log** | search, filter by action and outcome, date range, pagination, CSV export (ADMIN). Rows cannot be edited or deleted, even in the database. |

## 4. Roles and permissions (9.3)

Full details are in `documents/sprint10/SECURITY_REPORT.md`. In short:

- **One matrix** (`backend/app/core/permissions.py`) maps 21 permissions to the four roles. `/auth/me` sends the caller's list to the browser, and the frontend uses it **only to hide** what the server would refuse anyway.
- **Every API route is protected.** A test walks the FastAPI route table and fails if any non-public route lacks an authentication dependency, so a new route cannot ship unprotected by accident.
- **Frontend guards.** A `RequirePermission` wrapper shows *Access denied* on a direct URL. The sidebar and settings tabs are filtered.
- **Denied attempts are audited** with outcome `denied`.
- **Token revocation.** Logout, deactivation, a role or password change, and deletion invalidate every earlier token at once (`token_version`). Since Sprint 10 they also close the user's open WebSockets.
- **Login rate limits** apply per IP and per account, and blocked attempts are audited.

| | ADMIN | OPERATOR | ANALYST | OBSERVER |
|---|:-:|:-:|:-:|:-:|
| View fleet, missions, analytics, geofences | ✓ | ✓ | ✓ | ✓ |
| Fly / plan / edit missions, geofences, offline sync | ✓ | ✓ | | |
| Export analytics, create reports | ✓ | ✓ | ✓ | |
| System health, plugin list | ✓ | ✓ | | |
| Users, organization, plugin changes, audit log | ✓ | | | |

## 5. Notifications (9.4)

### 5.1 What creates a notification
| Source | Category → severity |
|---|---|
| Flight events from the Sprint 8 safety monitor: geofence breach/response/cleared, low battery, link lost/restored, safe-site selection/landing, automatic safety commands, any critical event | geofence / battery / connection / drone |
| Mission transitions: started, completed, aborted | mission / mission_complete / mission_failed |
| System health changes (down, degraded, recovered) | system (operators and admins only) |
| Plugin test failure | plugin |

### 5.2 How delivery works
1. The producer writes the notification **in the same database transaction** as the event that caused it. A database `dedupe_key` (unique per organization) makes sure one event gives one notification.
2. **After the commit**, a session hook hands the notification to the event loop through a thread-safe dispatcher. A rolled-back transaction sends nothing (`test_delivery_happens_only_after_commit`).
3. The notification is pushed on the existing `/ws/telemetry` socket as `{"type": "notification"}`. It is scoped by organization and, where set, by user or minimum role.
4. The browser shows a **toast**. Critical toasts stay until dismissed, at most four are shown, and duplicates are dropped. The bell's unread count updates.
5. A client that was disconnected **catches up** on reconnect with `GET /notifications?after=<last seen>`. Nothing is lost while offline.

Read and archived state is **per user** (`notification_states`), so one operator reading an alert does not clear it for the others.

### 5.3 Measured latency
The E2E test aborts five missions through the API and measures from the server's commit time (`created_at`) to the moment the toast is rendered. Each toast is matched to its own mission.

| Run | Latencies (ms), sorted | p50 | max | Target |
|---|---|---|---|---|
| Final run, 2026-12-16 (idle machine) | 7, 8, 10, 11, 11 | 10 | 11 | < 500 ✓ |
| 2026-12-15 (16-drone stress batch running on the same machine) | 15, 17, 20, 22, 70 | 20 | 70 | < 500 ✓ |

Raw file: `documents/sprint10/e2e/toast_latency.json`. This is a local measurement on one laptop (backend, browser and database on the same machine), not over a real network.

### 5.4 Notification center
The bell opens a panel listing the latest 50 notifications with filters for category and unread only, per-item mark as read/unread and archive, and **mark all read**. A notification tied to a mission links to that mission's replay. The API also supports date-range, archived and paginated queries (`GET /notifications`); the panel does not expose those yet.

## 6. How it fits together

**Database** (one Alembic migration, `b7d4e1f9a2c3_sprint9_10`, tested from an empty database):
- `organizations` gains contact details, time zone, preferences, defaults and the logo.
- `users` gains `token_version` and `deactivated_at`.
- New tables: `user_invitations`, `notifications`, `notification_states`, `plugin_configs`, `offline_sync_ops`.
- `audit_logs` gains organization, outcome and an e-mail snapshot, plus an append-only trigger.
- `geofences` gains a description and `updated_at`.

**APIs** (selection):
- `GET /analytics/{kpis|coverage|detections|battery|timeline}` (`?format=csv`)
- `GET/PATCH /organization`, `PUT/GET /organization/logo`
- `/users` and `/users/invitations`, `POST /auth/accept-invite`, `POST /auth/logout`
- `/plugins` (list / patch / validate / test), `GET /system/health`
- `GET /audit-logs`, `GET /audit-logs/export.csv`
- `/notifications` (list, unread count, read, read-all, archive)

**Frontend:**
- Lazy-loaded routes (see the Sprint 10 performance report).
- New chart components, analytics components, settings tabs, notification store/toasts/center, a permission hook and a route guard.

## 7. Test results

| Suite | Result | Notes |
|---|---|---|
| Backend: `test_sprint9_settings_rbac.py` | 28 passed | permission matrix, route inventory, user lifecycle, invitations, audit (append-only, scoping, export), plugins, health |
| Backend: `test_sprint9_analytics_notifications.py` | 14 passed | KPI values against the database, filters, every chart, CSV, org isolation, notification producers/scoping/read state/after-commit delivery, offline sync |
| Backend: `test_mission_events_ws.py` | 4 passed | mission events and notifications on the socket; sockets closed on logout/deactivation |
| Frontend unit (Vitest) | 53 passed | includes 16 Sprint 9/10 tests (`src/__tests__/sprint9-10.test.ts`): date-range presets/validation/bucket choice, chart axis helpers, permission check, query strings, offline sync queue, notification store (toast once, dedupe, unread count, toast cap) |
| E2E (Playwright, CI suite) | 8 passed | 6 of the 8 tests are Sprint 9 (RBAC, analytics, organization, users and invitations, plugins/health/geofences, notifications) |

The full backend suite and the CI timing are in `documents/sprint10/TEST_REPORT.md` and `E2E_REPORT.md`.

## 8. Problems found and fixed

| Problem | Fix |
|---|---|
| Charts overlapped: each SVG's measured width fed back into its own container | charts measure their wrapper (`useWidth`), and wrappers set `min-width: 0; overflow: hidden` |
| Toasts never arrived on pages that did not open the telemetry socket | the app shell opens the socket for every signed-in page |
| Re-enabling a plugin left its old "disabled" status | status resets to "unknown" until the next test |
| An existing WebSocket test broke because notifications share the socket | test split frames by type |
| Notification latency test could time the previous iteration's toast | timings now carry the mission id, and the test waits for its own mission's toast |

## 9. Limitations and what was not done

- **Recall** is not computed (missed objects are not labelled), and battery **state of health** is not available from PX4/ArduPilot telemetry. Both are shown as unavailable with the reason, not estimated.
- Organization **preferences and operational defaults are stored and validated but not yet applied**: the mission wizard still uses its own defaults, and units/date format do not change the display yet. Wiring them in is a follow-up.
- E-mail delivery of invitations is not implemented: the admin copies the one-time link. No SMTP server is configured in this project.
- Notifications are in-app only; there is no SMS or e-mail push.
- Analytics are computed on request (SQL aggregation). They were not load-tested on large histories; years of high-rate telemetry may need TimescaleDB continuous aggregates.
- All screenshots and measurements are from simulated and demo data on one laptop. No real aircraft was flown in Sprint 9.

## 10. Screenshot walkthrough

Screenshots are written by the E2E suite (`SHOTS=1`) into `screenshots/`. Video recordings of each E2E test are in `recordings/`; they are kept locally and not pushed to GitHub.

| # | File | Shows |
|---|---|---|
| 01 | `screenshots/01_analytics_overview.png` | KPI tiles split by source, coverage, detections by class, battery chart |
| 02 | `screenshots/02_coverage_drilldown.png` | clicking a coverage bar lists that bucket's missions |
| 03 | `screenshots/03_battery_tooltip.png` | battery chart tooltip |
| 04 | `screenshots/04_mission_timeline_gantt.png` | mission Gantt with event markers |
| 05 | `screenshots/05_settings_organization.png` | organization settings |
| 06 | `screenshots/06_settings_users_roles.png` | users, roles and invitation |
| 07 | `screenshots/07_settings_geofence_library.png` | geofence library (4 seeded zones) |
| 08 | `screenshots/08_settings_plugins.png` | plugin registry (secrets shown only as configured / not configured) |
| 09 | `screenshots/09_settings_system_health.png` | system health |
| 10 | `screenshots/10_settings_audit_log.png` | audit log with filters |
| 11 | `screenshots/11_notification_toast.png` | real-time toast |
| 12 | `screenshots/12_notification_center.png` | notification center (category and unread filters, mark all read) |
| 13 | `screenshots/13_rbac_observer_access_denied.png` | an observer opening an admin URL |

## 11. How to run it

```bash
# database, NATS etc. as in earlier sprints, then:
cd backend
alembic upgrade head
python scripts/seed_e2e.py          # optional: one user per role + a recorded simulated survey
uvicorn app.main:app --port 8000
cd ../frontend && npm run dev
# E2E suite (starts its own API on :8010 and Vite on :5180, isolated database):
DATABASE_URL=postgresql+psycopg2://dronematrx:dronematrx@localhost:5433/dronematrx_e2e python ../backend/scripts/seed_e2e.py
npx playwright test -c playwright.ci.config.ts          # SHOTS=1 for screenshots, RECORD=1 for video
```

## 12. Where the code lives

| Area | Backend | Frontend |
|---|---|---|
| Analytics | `app/services/analytics.py`, `app/api/routes/analytics.py` | `components/analytics/*`, `components/charts/*`, `lib/dateRange.ts`, `pages/AnalyticsPage.tsx` |
| Settings | `app/services/user_admin.py`, `plugins.py`, `system_health.py`, `app/api/routes/admin.py`, `system.py` | `components/settings/*`, `pages/SettingsPage.tsx`, `pages/AcceptInvitePage.tsx` |
| RBAC | `app/core/permissions.py`, `app/api/deps.py`, `app/core/rate_limit.py`, `app/models/audit_log.py` | `lib/permissions.ts`, `components/auth/RequirePermission.tsx`, `SidebarNav.tsx` |
| Notifications | `app/services/notifications.py`, `app/websocket/connection_manager.py` | `store/useNotificationStore.ts`, `components/notifications/*` |
| Tests | `tests/test_sprint9_*.py`, `tests/test_mission_events_ws.py` | `src/__tests__/sprint9-10.test.ts`, `e2e/sprint910.spec.ts` |
