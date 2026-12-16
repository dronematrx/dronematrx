# Drone MatrX: Sprint 9 & 10 Security Report

Date: 2026-12-15 · Branch `sprint-9-10` · Status labels: NOT STARTED / IN PROGRESS / IMPLEMENTED / TESTED / BLOCKED

This report covers the security work in Sprint 9.3 (complete RBAC) and the Sprint 10 hardening pass. Every claim below comes with the automated test that checks it. Items that were not tested are listed as such in section 9.

## 1. Summary

| Area | Status | Evidence |
|---|---|---|
| Central permission matrix (backend is the only authority) | TESTED | `test_permission_matrix_and_me`, `test_every_api_route_requires_authentication_except_the_public_ones` |
| Every non-public API route requires authentication | TESTED | route inventory test (walks the FastAPI route table) |
| Role-based access on admin APIs, mission and geofence writes | TESTED | `test_operator_cannot_use_admin_apis`, `test_observer_cannot_edit_geofences_or_missions` |
| Denied attempts recorded in the audit log | TESTED | `test_denied_writes_are_audited` |
| Token revocation (logout, deactivation, role or password change) | TESTED | `test_logout_revokes_the_token`, `test_user_lifecycle_and_guards` |
| Open WebSockets closed on revocation (**fixed in Sprint 10**) | TESTED | `test_logout_closes_the_users_open_socket`, `test_deactivation_closes_the_users_open_socket`, E2E logout test |
| Login and invitation rate limits | TESTED | `test_login_rate_limit_per_account`, `test_invitation_flow` |
| Audit log: organization-scoped, append-only in the database | TESTED | `test_audit_log_is_org_scoped`, `test_audit_log_is_append_only_in_the_database` |
| Tenant isolation (users, analytics, notifications, telemetry, offline sync) | TESTED | see section 4 |
| Plugin secrets never stored or returned | TESTED | `test_plugins_never_expose_secrets_and_validate_config` |
| Logo upload (no SVG, magic-byte check, size cap, safe headers) | TESTED | `test_logo_upload_accepts_png_and_rejects_svg_and_spoofed` |
| CSV exports safe against spreadsheet formula injection (**analytics fixed in Sprint 10**) | TESTED | `test_csv_cells_are_formula_safe_and_empty_cells_stay_empty`, audit export test |
| Production refuses published development secrets (**new in Sprint 10**) | TESTED | `test_sprint10_config_hardening.py` (5 tests) |
| Offline data: wiped on logout, never caches API responses | TESTED | E2E logout test, offline lifecycle script (14/14), see `OFFLINE_TEST_REPORT.md` |
| External penetration test | NOT STARTED | not in scope; see section 9 |

## 2. Roles and permissions (Sprint 9.3)

The matrix lives in one place, `backend/app/core/permissions.py`. Routes depend on `RequirePermission("<name>")`; older routes use `RequireRole` gates expressed in the same four roles. `/auth/me` returns the caller's permission list, which the frontend (`src/lib/permissions.ts`) uses **only to hide** controls and routes. Hiding is cosmetic; the server refuses anyway.

| Permission | ADMIN | OPERATOR | ANALYST | OBSERVER |
|---|:-:|:-:|:-:|:-:|
| fleet / missions / analytics / notifications / geofences / organization: view | ✓ | ✓ | ✓ | ✓ |
| fleet, missions, geofences, landing sites: manage; offline sync | ✓ | ✓ | | |
| analytics export, report creation | ✓ | ✓ | ✓ | |
| system health, plugin list | ✓ | ✓ | | |
| plugins manage, organization manage, users view/manage, audit view/export | ✓ | | | |

Frontend guards: `RequirePermission` wraps the Analytics and Settings pages and shows *Access denied* (testid `access-denied`) on a direct URL; `SidebarNav` and `SettingsTabs` filter by permission. The E2E test *RBAC: navigation, settings tabs and direct URLs follow the role* checks this in a real browser for the observer and the admin.

User-management guards (`test_last_admin_and_self_modification_are_blocked`): an admin cannot demote, deactivate or delete themselves, and the last active admin of an organization cannot be removed.

## 3. Authentication and sessions

| Control | How it works |
|---|---|
| Passwords | bcrypt hashes; minimum length enforced on create, invite acceptance and reset |
| Access tokens | HS256 JWT, 60 min; claim `tv` (token version) must equal `users.token_version` on **every** request (`api/deps.py`) and when a WebSocket opens |
| Revocation | logout, deactivation, role change, password reset and deletion bump `token_version`: every earlier token stops working at once |
| Open WebSockets (Sprint 10 fix) | A token was only checked when the socket opened, so a logged-out or deactivated user's open socket kept receiving telemetry and notifications. Now revocation also closes that user's sockets with code **4401** (`ConnectionManager.close_user`, called through the same thread-safe dispatcher notifications use, after the commit). On 4401 the browser makes one `/auth/me` call; the 401 clears the token and returns to the login page, and the client stops reconnecting. |
| Rate limits | login: 30 attempts/min per IP and 10 failures per 15 min per account; invitation acceptance: 20/min per IP. Blocked attempts are audited (`login_rate_limited`). Limits are in-process (single API instance); see section 9. |
| Invitations | 32-byte random token, only its SHA-256 is stored, single use, 7-day expiry, revocable; the token is removed from the browser URL before the page renders |
| Failed logins | audited with the e-mail but never the password (`test_failed_login_is_audited_without_password`) |
| Production secrets (Sprint 10) | With `ENVIRONMENT=production` the API **refuses to start** if `JWT_SECRET`, `SIGNED_URL_SECRET` or `MINIO_SECRET_KEY` still hold the published development values, or if `JWT_SECRET` is shorter than 32 characters. Development and tests are unaffected. |

The E2E test *logout revokes the session and wipes offline data* signs the same user in on two browser contexts (two devices) and logs out on one. The old token is then refused with 401, the local offline data is wiped, and the other device returns to the login page by itself within 15 s. That test proves the outcome, not the mechanism. The socket close is proven at the API level by the two WebSocket tests.

## 4. Tenant isolation

| Data | Test |
|---|---|
| Users of another organization: invisible and not editable | `test_users_of_another_organization_are_invisible` |
| Audit log rows | `test_audit_log_is_org_scoped` |
| Analytics (every chart and KPI) | `test_analytics_never_mixes_organizations` |
| Notifications (organization, user and role targeting) | `test_notification_scoping_user_role_and_org`, `test_role_and_user_targeting` |
| Live telemetry, drone alerts, comms and ORCA snapshots over the WebSocket (**leak found in the Sprint 9 audit and fixed**: these were broadcast to every organization) | `test_telemetry_is_org_scoped_and_batched_without_losing_samples`, `test_multi_drone_snapshots_are_filtered_per_org` |
| Mission events | `test_events_do_not_leak_to_other_organizations` |
| Offline sync: operation ids cannot be replayed across users or organizations; every operation is re-authorised on sync | `test_offline_sync_reauthorises_and_isolates` |

## 5. Audit log

- Columns added in Sprint 9: `organization_id`, `outcome` (`success | denied | failure`) and a `user_email` snapshot (kept if the user is later deleted).
- **Append-only in PostgreSQL**: a trigger rejects every `UPDATE` and `DELETE` on `audit_logs`. The single exception is the foreign-key `SET NULL` when a user is deleted. `test_audit_log_is_append_only_in_the_database` runs raw SQL against the table and expects the error.
- The API has read and export endpoints only (`GET /audit-logs`, `GET /audit-logs/export.csv`), both ADMIN-only.
- Recorded actions include logins (success, failure, rate-limited), logout, user create/invite/role/deactivate/delete, organization and logo changes, plugin changes, geofence changes, and every **denied** write.

## 6. Input and output handling

| Item | Control |
|---|---|
| Organization logo | PNG, JPEG or WebP only (**no SVG**, which can carry script). The first bytes must match the declared type (spoofed files rejected); 512 KB cap. Served with `X-Content-Type-Options: nosniff` and `Content-Security-Policy: default-src 'none'`. |
| CSV exports (audit, every analytics chart) | Text cells starting with `=`, `+`, `-`, `@`, TAB or CR get a `'` prefix so spreadsheets do not run them as formulas. **Sprint 10 fix:** the analytics exporter missed TAB and CR, and turned every *empty* text cell into a lone `'`. Numbers (including negative values) are left as numbers. |
| Plugin configuration | Validated per plugin. Tile URLs must be `https` (the E2E test checks that an `http://` URL is rejected). Secrets are **never** stored in the database or returned: the registry reports only whether the server environment variable is set (e.g. `HWBRIDGE_TOKEN: configured`). No `cryptography` package was added (see the decisions table in the implementation plan). |
| Request bodies | Pydantic models with lengths and ranges, e.g. offline sync takes at most 200 operations, operation ids of 8–80 characters and notes up to 2,000 characters. |

## 7. Offline mode security (Sprint 10.4)

- The service worker caches **only** the app shell (`/`, `index.html`, hashed `/assets/*`) and viewed map tiles. It never caches API responses, which could hold another user's data after logout. The offline lifecycle script checks every Cache Storage entry: **0 API responses**.
- Offline data (last user profile, mission snapshot, queued operations) lives in IndexedDB and is **wiped on logout**, together with any `dm-data-*` caches. Checked in E2E and in the lifecycle script (`kv: 0, ops: 0`). Writes still in flight from the old session are skipped once the token is gone (defect 7), and the E2E test checks the stores stay empty a second after logout.
- After logout, an offline start shows the login page and no mission data (lifecycle step 14).
- Queued operations carry their owner; a device only sends its own user's operations, and the server re-authorises every operation on sync.
- **Trade-off:** logging out discards operations that have not been sent yet. Security wins over durability here, so an operator should sync before logging out. This is recorded as a limitation.
- Map tiles are kept after logout. They are public base-map images, not user data.

## 8. Defects found and fixed during Sprint 9 and 10

| # | Defect | Severity | Fix |
|---|---|---|---|
| 1 | Drone alerts, comms and ORCA snapshots were broadcast to every organization's clients | High (cross-tenant data) | org-scoped fan-out (`websocket/fanout.py`) |
| 2 | No logout; deactivated users kept valid tokens until expiry | High | `token_version` revocation |
| 3 | Audit rows had no organization or outcome and could be edited | Medium | migration + append-only trigger |
| 4 | Open WebSockets survived logout, deactivation, role change and deletion | Medium | `close_user` on revocation + browser 4401 handling |
| 5 | Production could start with the published development JWT secret | High (token forgery) if deployed that way | start-up check |
| 6 | Analytics CSV: TAB/CR not neutralised; empty cells exported as `'` | Low | shared rule with the audit export |
| 7 | A profile or mission-snapshot write still in flight at logout could land after the offline wipe and leave the previous user's data on the device (found by the E2E logout test) | Medium (data left on a shared device) | `kv` writes check for a signed-in token when their IndexedDB transaction is created; logout clears the token first (`offline/db.ts`) |

## 9. Not covered / known limitations

- **No external penetration test or dependency audit** (e.g. `pip-audit`, `npm audit`) was run in this sprint. Both are recommended before any deployment.
- Rate limits are held in memory in one API process. Several API instances behind a load balancer would each count separately; a shared store (e.g. Redis) would be needed.
- The WebSocket token is passed as a query parameter (browsers cannot set headers on WebSocket). The backend log masks it as `token=[REDACTED]`, but a reverse proxy could log it; configure proxies not to log query strings for `/ws/`.
- Access tokens are kept in `localStorage`, readable by any script on the page. There is no known XSS path (React escapes output, SVG uploads are refused), but an HttpOnly-cookie session would be stronger.
- No TLS in the development stack. HTTPS termination is a deployment step.
- There is no multi-factor authentication.
