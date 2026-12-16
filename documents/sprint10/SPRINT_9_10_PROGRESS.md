# Drone MatrX: Sprint 9 & 10 Progress Log

Branch `sprint-9-10`. Plan: `documents/sprint9/SPRINT_9_10_IMPLEMENTATION_PLAN.md`.
Status labels: NOT STARTED / IN PROGRESS / IMPLEMENTED / TESTED / BLOCKED

## Current status

| Item | Status | Notes |
|---|---|---|
| 9.1 Analytics dashboard | TESTED | KPIs, coverage drill-down, detections (reviewed precision; recall shown as unavailable), battery, Gantt, date range, CSV per chart |
| 9.2 Settings | TESTED | organization, users & roles, geofence library, plugins, system health, audit log |
| 9.3 RBAC | TESTED | one permission matrix, route-inventory test, UI guards, denied attempts audited, token revocation |
| 9.4 Notifications | TESTED | 7–11 ms commit → toast (idle), 15–70 ms under load |
| 10.1 E2E + CI | TESTED locally (8/8, 45.5 s); CI job IMPLEMENTED | CI result: see the timeline below |
| 10.2 16-drone stress | TESTED (simulation) | 10/10 consecutive runs, 7/7 soak runs, memory flat |
| 10.2 ORCA | TESTED in harness; **limitation** on the PX4 SIH path | closest simulated pass 0.54 m |
| 10.3 Performance | TESTED | Lighthouse ≥ 91 on all 10 pages, initial JS 80.7 KB gzip, map 60 fps |
| 10.4 Offline | TESTED | lifecycle 14/14 |
| Documentation | TESTED | reports in `documents/sprint9/` and `documents/sprint10/` |

## Timeline

| Date (UTC) | Step |
|---|---|
| 2026-12-15 | Audit and plan; decisions approved (PX4 SIH for 16 drones, viewed tiles only, Lighthouse dev dependency) |
| 2026-12-15 | Sprint 9: migration `b7d4e1f9a2c3`, analytics, settings, permission matrix, notifications; Sprint 10: E2E suite and CI job, code splitting, telemetry batching, offline mode |
| 2026-12-15 | Full backend suite 541 passed; first E2E evidence run (screenshots, recordings) |
| 2026-12-15 | 16-drone SIH bring-up: PX4 port patch for instances > 9, SIH home fix; first stress batches found the telemetry stall, the HOLD-after-failed-upload defect and the stop-during-start-up leak |
| 2026-12-15 → 16 | Overnight batch interrupted (laptop slept, token expired); harness re-login and keep-awake added |
| 2026-12-16 05:20 | 10-run batch: run 3 cascaded (13/48) → upload concurrency limit, cool-down round; seeded drones taking fleet slots → fixed |
| 2026-12-16 06:20 | Restarted batch: run 2 40/48 (CBBA did not converge under load) → keep-routes fallback |
| 2026-12-16 10:08 | Restarted batch blocked by a stalled NATS backlog → tagged durables recreated on every start |
| 2026-12-16 10:13–11:54 | **Final 10 consecutive runs: 10/10, 480/480 tasks** |
| 2026-12-16 11:54–13:01 | **60-minute soak: 7/7 runs, backend memory flat** |
| 2026-12-16 13:15 | Lighthouse: accessibility fixes, then every category ≥ 91 |
| 2026-12-16 13:20 | E2E found a write-after-logout leak → fixed; suite 8/8 in 45.5 s; offline lifecycle 14/14 |
| 2026-12-16 | Full backend suite re-run (`TEST_REPORT.md`); commit and push of `sprint-9-10`; CI run |

## Open items carried forward

- ORCA in the loop for SITL drones, or crossing-aware altitude layers (stress report §5).
- Cap the NATS `DRONES` stream size for long unattended operation.
- Apply organization preferences and operational defaults in the UI.
- E-mail delivery of invitations (no SMTP server configured).
- Dependency audit (`pip-audit`, `npm audit`) and an external penetration test before deployment.
- Compression on the production web server; `robots.txt`; hero image in WebP/AVIF.
