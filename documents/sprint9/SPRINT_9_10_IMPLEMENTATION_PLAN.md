# Sprint 9 & 10 — Audit and Implementation Plan

Date: 2026-12-15 · Branch: `sprint-9-10` (from `sprint-7-8`)

## 1. Existing architecture (audit)

| Layer | What exists | Reused for |
|---|---|---|
| Backend | FastAPI, SQLAlchemy 2, Alembic (head `f3c7a9d2b501`), PostgreSQL 16 + PostGIS + TimescaleDB (`drone_telemetry` hypertable), NATS JetStream, MinIO | everything |
| Auth | JWT access tokens (`/auth/login`, `/auth/me`), bcrypt, roles `ADMIN / OPERATOR / OBSERVER / ANALYST`, `RequireRole` gates in `app/api/deps.py` (~140 route dependencies) | 9.3 central permissions |
| Audit | `audit_logs` (user, action, resource, resource_id, ip, metadata, timestamp), ~40 actions recorded; **no organization id, no outcome, no read API, editable at DB level** | 9.2-F |
| Real time | one authenticated WebSocket `/ws/telemetry`, org-tagged `ConnectionManager.broadcast_json`; types `telemetry`, `mission`, `command`, `detection`, `safety`, … | 9.4 notifications (same socket) |
| Events | `flight_events` (Sprint 8: geofence, battery, link, RTL), `mission_state_history`, `simulation_events` | notifications, analytics, Gantt |
| Data for analytics | `missions` (status, start/end, AOI geography, execution_mode live/simulation), `task_assignments`, `drone_telemetry` (lat/lon/alt/speed/soc, 1 Hz), `drones` (`simulated`, `hardware`, cycles), `detections` (confidence + **operator review accepted/rejected**), `ml_models` | 9.1 |
| Settings UI | `/settings` tabs: Geofences (map editor), Model Management, Safe Landing & Recovery | 9.2 |
| Analytics UI | `/analytics` = Sprint 4 ops telemetry/bus view; `AnalyticsDashboard.tsx` = old in-memory demo (swarm store) | replaced by real dashboard; ops view kept as a tab |
| Simulation | `simhost` container: PX4 v1.15.4 SITL + Gazebo Harmonic, `SIM_MAX_INSTANCES=8`; largest fleet flown in lockstep: 3 (Sprint 5 report) | 10.2 |
| CBBA / ORCA | `app/services/coordination/` (CBBA), `app/services/orca/` | 10.2 validation (not replaced) |
| Frontend | React 19, Vite 8, Zustand, react-leaflet, Playwright, Vitest; **no chart library, no service worker, no IndexedDB**; one 945 kB (283 kB gzip) JS chunk | 9.x / 10.3 / 10.4 |
| CI | GitHub Actions: backend pytest (real DB + NATS), hwbridge, frontend lint/typecheck/unit; **no E2E job** | 10.1 |

**Defects found during the audit (fixed in this sprint):**
- `runtime.py` broadcasts `drone_alert`, `comms`, `comms_event` and `orca` with no organization, so every organization's clients receive them (tenant leak).
- There is no logout and no user-management API, and deactivated users keep valid tokens until they expire.
- Audit rows carry no organization and no outcome, and nothing stops them from being updated or deleted.

## 2. Decisions (approved 2026-12-15)

| Topic | Decision |
|---|---|
| 16-drone simulation | **PX4 SIH** (PX4's built-in physics, headless, no Gazebo) for 16 real PX4 flight stacks through the same simhost → backend → CBBA/ORCA path. Gazebo stays the reference for ≤ 8. Results labelled SIH. |
| Offline map tiles | Cache **viewed** tiles only (OSM tile policy forbids bulk prefetch). Area prefetch exists but is enabled only for a configured tile URL the operator owns/licenses; disabled for openstreetmap.org. |
| Lighthouse | `lighthouse` npm dev-dependency approved. Charts are hand-written SVG; service worker and IndexedDB code hand-written (no other new packages). |
| Plugin secrets | No `cryptography` package → secrets are never stored in the database or returned; they stay in server environment variables. The registry reports "secret configured: yes/no". |

## 3. Gap analysis

### Sprint 9
| Item | Gap |
|---|---|
| 9.1 Analytics | No aggregation API, no charts, no date range, no CSV per chart, no Gantt. Detection **accuracy** can only be computed from human labels: operator review (accepted = true positive, rejected = false positive) gives *reviewed precision*; **recall needs labelled missed objects, which do not exist → shown as unavailable**. Battery *state of health* is not reported by PX4/ArduPilot telemetry → the KPI is current charge + cycle count, labelled as such. |
| 9.2 Settings | Organization: only name/logo_url. Users: no API. Geofences: CRUD exists, no enable/disable in UI. Plugins, System health, Audit log UI: missing. |
| 9.3 RBAC | Role gates exist but are per-route constants; no permission list for the frontend, no route guard by role, no denied-attempt audit, no automated "every route is protected" check, no rate limit on login. |
| 9.4 Notifications | Missing entirely (Sprint 8 SafetyAlerts banner is Mission-Control only). |

### Sprint 10
| Item | Gap |
|---|---|
| 10.1 E2E | Playwright specs exist per sprint (evidence capture), not a CI suite; no isolated test org; no CI job. |
| 10.2 Stress | 8-instance cap, no SIH mode, no failure-injection harness, no long-run metrics sampler. |
| 10.3 Performance | No code splitting (single 283 kB gzip chunk, heavy map/replay loaded on every route); WS telemetry sent one message per sample. |
| 10.4 Offline | No service worker, no local DB, no sync endpoint, no idempotency/conflict handling. |

## 4. Database changes (one migration, `b7d4e1f9a2c3_sprint9_10`)
- `audit_logs`: `organization_id` (backfilled from the user), `outcome` (`success|denied|failure`), `user_email` snapshot; **append-only trigger** (UPDATE/DELETE rejected except FK `SET NULL`).
- `organizations`: description, contact email/phone, address, timezone, preferences JSONB, operational defaults JSONB, logo bytes + type, `updated_at`.
- `users`: `token_version` (logout / deactivation / role change revoke tokens immediately), `deactivated_at`.
- `user_invitations`: hashed one-time token, role, expiry, accepted_at.
- `notifications` + `notification_states` (per-user read/archived), unique `(organization_id, dedupe_key)`.
- `plugin_configs`: per-org enable flag, non-secret config, last check/success/error.
- `offline_sync_ops`: client operation id (unique) → stored result, for idempotent replay.
- `geofences`: `description`, `updated_at`.

## 5. API changes (all under `/api/v1`)
- `GET /analytics/{kpis|coverage|detections|battery|timeline}?from&to&bucket[&format=csv]`
- `POST /auth/logout`; `/auth/me` adds `permissions`
- `GET/PATCH /organization`, `PUT/GET /organization/logo`
- `/users` list/create/patch/deactivate/delete, `/users/invitations` create/list/revoke, `POST /auth/accept-invite`, `GET /users/{id}/activity`
- `PATCH /geofences/{id}` gains `active`
- `/plugins` list / patch / `validate` / `test`
- `GET /system/health` (`?refresh=1`)
- `GET /audit-logs` (filters, search, pagination) and `/audit-logs/export.csv`; no write endpoints
- `/notifications` list, unread count, mark read, read-all, archive; WebSocket type `notification`
- `POST /offline/sync` (batch of client operations; idempotent, conflict-checked)

## 6. File plan
Backend (new): `core/permissions.py`, `core/rate_limit.py`, `services/analytics.py`, `services/notifications.py`, `services/system_health.py`, `services/plugins.py`, `services/offline_sync.py`, `api/routes/{analytics,admin,notifications,system,offline}.py`, `models/sprint9_10.py`, migration, tests `test_sprint9_*.py`, `test_sprint10_*.py`, `scripts/seed_e2e.py`, `scripts/stress16.py`.
Backend (modified): `api/deps.py`, `routes/auth.py`, `routes/geofences.py`, `routes/__init__.py`, `repositories/audit_repository.py`, `services/runtime.py` (org scoping, telemetry batching), `services/flight_events.py` + mission state service (notifications), `websocket/connection_manager.py` (user targeting).
Simulation: `sim/simhost` SIH mode (`SIM_PHYSICS=sih`), instance cap configurable.
Frontend (new): `components/charts/*` (SVG line/bar/histogram/Gantt), `pages/AnalyticsPage` dashboard, `components/settings/{Organization,Users,Plugins,SystemHealth,AuditLog}*.tsx`, `components/notifications/*`, `lib/permissions.ts`, `components/auth/RequirePermission.tsx`, `offline/{db,queue,sync}.ts`, `public/sw.js`, E2E `e2e/suite/*.spec.ts` + `playwright.ci.config.ts`.
Frontend (modified): `router.tsx` (lazy routes + guards), `SidebarNav`, `TopNavBar` (bell), `SettingsTabs`, telemetry provider (batch messages).
CI: `.github/workflows/ci.yml` adds an `e2e` job.

## 7. Testing strategy
Unit + API tests per module against the real PostGIS/Timescale test DB; a route-inventory test asserting every non-public route has an auth dependency and each role's access matches the matrix; cross-org isolation tests; Vitest for charts/CSV/date range/offline queue; Playwright CI suite on an isolated seeded org; SIH 16-drone stress runs (10 consecutive + 60 min) with a metrics sampler; Lighthouse on built preview.

## 8. Risks
| Risk | Mitigation |
|---|---|
| 16 drones on a 15 GB laptop with 8 GB Docker VM | SIH (no Gazebo rendering); measure and report actual limits; never claim Gazebo-16 |
| C: drive nearly full (Docker/WSL) | temp and artefacts on D:; monitor free space during long runs |
| Long runs (10 × 16-drone + 60 min) | scripted, unattended, metrics persisted incrementally |
| Lighthouse > 90 with a map-heavy app | code splitting + lazy map; measured on documented conditions, failures reported |
| CI E2E < 10 min | prebuilt frontend, parallel workers, DB image cached; report actual time |
| Append-only audit trigger vs. existing deletes (user delete → `SET NULL`) | trigger permits only FK nulling |

## 9. Execution sequence
Phase 1 Analytics → 2 Settings → 3 RBAC → 4 Notifications → 5 E2E + CI → 6 SIH stress → 7 Performance → 8 Offline → 9 Hardening, documentation, evidence (`documents/sprint9`, `documents/sprint10`), commit.

## 10. Status at the end of Sprint 10 (2026-12-16)

| Item | Status | Where |
|---|---|---|
| 9.1 Analytics dashboard | TESTED | `sprint9/SPRINT_9_REPORT.md` §2 |
| 9.2 Settings (organization, users & roles, geofences, plugins, system health, audit log) | TESTED | `SPRINT_9_REPORT.md` §3 |
| 9.3 Complete RBAC | TESTED | `SPRINT_9_REPORT.md` §4, `sprint10/SECURITY_REPORT.md` |
| 9.4 Notifications | TESTED | `SPRINT_9_REPORT.md` §5 |
| 10.1 Playwright E2E + CI | TESTED (CI e2e job 3 min 8 s; the CI backend job fails as since Sprint 6, open item) | `sprint10/E2E_REPORT.md` |
| 10.2 16-drone stress (CBBA, failure injection, 10 runs, 60 min) | TESTED (PX4 SIH, simulation only) | `sprint10/SIMULATION_STRESS_REPORT.md` |
| 10.2 ORCA at 16 drones | TESTED in the ORCA harness; not active on the PX4 SIH path (limitation) | `SIMULATION_STRESS_REPORT.md` §5 |
| 10.3 Performance | TESTED | `sprint10/PERFORMANCE_REPORT.md` |
| 10.4 Offline mode | TESTED | `sprint10/OFFLINE_TEST_REPORT.md` |

Deviations from this plan:
- §8 risk "Gazebo-16" was avoided as planned: 16 drones run on PX4 SIH, and Gazebo stays capped at 8 per host.
- The stress test needed ten fixes that were not in the plan (simhost ports, NATS durables, orchestrator re-planning, CBBA fallback); see the stress report §3.
- Organization preferences and operational defaults are stored but not yet applied by the UI (Sprint 9 report, limitations).
