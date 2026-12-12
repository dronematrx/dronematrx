# Sprint 7 & 8 — Security Report

Scope: everything added in Sprint 7 (replay, reports, object storage, signed links, clip/snapshot export) and Sprint 8
(ONNX perception, model upload/deployment, runtime geofence enforcement, safe landing sites, recovery policy).
Each control below names the code that implements it and the test that proves it. Status values: **TESTED** (an automated
test exercises it), **IMPLEMENTED** (in code, not automatically tested), **OPEN** (known gap / residual risk).

## 1. Findings fixed during this sprint

| # | Finding | Severity | Fix | Proof |
|---|---|---|---|---|
| F1 | **PDF markup injection → local file read.** ReportLab `Paragraph` parses a mini-HTML; an operator-controlled mission name / event message such as `<img src="/etc/…"/>` made the renderer embed a file from the server into the PDF. Verified exploitable before the fix. | High | All user-derived text is XML-escaped before it reaches a `Paragraph` (`reports/pdf.py`: table cells, title, missing-data notes). Drawing labels are not markup-parsed. | `test_pdf_does_not_interpret_markup_in_user_text` — **TESTED** |
| F2 | Expired-link denials were audited without the resource id (claims discarded on expiry). | Low | An expired but correctly signed token now carries its (authentic) claims into the denial audit entry. | `test_expired_link_returns_403_and_is_logged` — **TESTED** |
| F3 | Site selection over 100 ms with 1 000 sites (geometry on every site). | Low (availability of a safety function) | Cheap filters first, geometry lazily nearest-first. | `test_nearest_site_under_100ms_with_1000_sites` — **TESTED** |
| F4 | Monitor status endpoint returned every organization's drones. | Medium (info leak) | Monitor state is tagged with the organization and filtered. | code review; endpoint smoke test |
| F5 | **A new or changed geofence was enforced up to 5 s late.** The 1 Hz monitor caches each organization's zones for 5 s and geofence create/update/delete/import did not invalidate it. Found in the live SITL run: breach flagged 3.63 s after the zone appeared. | Medium (safety function latency) | All four geofence mutations invalidate the monitor cache (landing-site and policy changes already did). Live re-run: breach flagged 0.69 s after the zone appeared. | `test_geofence_changes_reach_the_monitor_immediately` — **TESTED**; `sprint8/evidence/live_geofence_demo.json` |
| F6 | **Cancelled exports leaked their temp directory on Windows.** The cancel raised out of the ffmpeg progress loop while ffmpeg was still running; its open output file blocked `rmtree(ignore_errors=True)`, which hid the failure. Two `dmx-export-*` directories (~67 MB each) were found in the system temp folder. The "always removed" claim in §3 was therefore not true on Windows. | Low (disk exhaustion; clip frames of mission video left on disk) | `ffmpeg.run` always kills and reaps ffmpeg before returning or raising; job cleanup retries and logs any leftover instead of ignoring it. | `test_cancel_terminates_ffmpeg` now asserts no `dmx-export-*` directory remains — **TESTED** |
| F7 | `GET /video/feeds/{id}/recordings` returned 500 for a feed that never recorded (MediaMTX answers 400 "no such file"). | Low (error handling) | Uses the tolerant helper; returns an empty list. | `test_recording_a_live_path_republishes_it_and_unrecorded_list_is_empty` — **TESTED** |
| F8 | Enabling recording on a live feed silently did nothing (MediaMTX keeps a live path on its starting config), so DVR evidence could be missing without any error. | Low (integrity of recorded evidence) | The backend re-publishes the live path (kicks the RTSP publisher, which reconnects) so the per-path recording config applies. Only roles allowed to change recording can trigger it. | same test — **TESTED**; verified live (SITL recording then used for model validation) |

## 2. Storage and download links (7.3)

| Control | Implementation | Status |
|---|---|---|
| Credentials server-side only | MinIO keys only in backend settings; the browser never receives a storage URL. | **TESTED** (`test_download_via_signed_link_is_audited`: URL has no MinIO host/port) |
| Private bucket | `MinioStorage` creates the bucket without any public policy. | IMPLEMENTED |
| Object keys | `org/<org>/missions/<mission>/<item>/<file>`; every segment must match `^[A-Za-z0-9._-]+$`, `.`/`..` rejected; local backend has a path-escape check. | IMPLEMENTED |
| Signed links | `base64url(json).base64url(HMAC-SHA256)`; payload = kind, resource, artifact, organization, issuer, iat, exp; constant-time compare. | **TESTED** (`test_signed_link_roundtrip_expiry_and_tamper`) |
| 7-day expiry, expired → 403 | Verified server-side on every request; `LINK_EXPIRED`. | **TESTED** |
| Organization isolation | A valid token naming another organization → 404; report / export / replay / model / site endpoints of another org → 404 (not 403, so existence is not revealed). | **TESTED** (`test_link_for_other_org_and_cross_org_token`, `test_replay_is_organization_scoped`, `test_models_are_organization_scoped`, `test_sites_are_organization_scoped`) |
| Audit | `file_link_issued`, `file_accessed` (with IP, user agent, size), `file_access_denied` (reason). | **TESTED** |
| Response hardening | `Content-Disposition: attachment`, `X-Content-Type-Options: nosniff`, `Cache-Control: no-store`. | **TESTED** (disposition) / IMPLEMENTED |
| Links are bearer tokens | Anyone holding a link can download until expiry (same model as a presigned URL). Mitigated by 7-day expiry + audit; no revocation list yet. | **OPEN** (by design; revocation = rotate `SIGNED_URL_SECRET`) |

## 3. Reports and exports (7.2, 7.4)

| Control | Implementation | Status |
|---|---|---|
| Role gate | Generate / export / issue links: ADMIN, OPERATOR, ANALYST. OBSERVER read-only. | **TESTED** (`test_observer_cannot_generate_reports`, `test_export_rejects_foreign_feed_and_observer`) |
| CSV formula injection | Cells starting with `= + - @ \t \r` are prefixed with `'`. | **TESTED** (`test_csv_cells_cannot_become_formulas`) |
| JSON schema | Report JSON validated against the Pydantic-generated schema (`extra=forbid`) before anything is stored. | **TESTED** |
| ffmpeg | Always an argument list (never a shell); inputs are server-generated temp paths; filter strings built only from whitelisted PiP positions; output size and duration bounded (`CLIP_MAX_DURATION_S`). | **TESTED** (validation cases) |
| Feed scoping | An export may only use feeds of drones that belong to the mission and organization. | **TESTED** (`FEED_NOT_FOUND`) |
| Temp files | Private temp dir per job, removed on success, failure and cancel; ffmpeg is reaped first so Windows file locks cannot block removal; a leftover is logged. | **TESTED** (`test_clip_with_pip_is_exported_and_downloadable`, `test_cancel_terminates_ffmpeg`) — see F6 |

## 4. Model upload and deployment (8.2)

| Control | Implementation | Status |
|---|---|---|
| Who | Upload / validate / approve / deploy / disable / delete: **ADMIN only**. Threshold: ADMIN, OPERATOR. | **TESTED** (`test_roles_and_threshold`) |
| File handling | `.onnx` only; streamed with a hard size cap (`MODEL_MAX_UPLOAD_MB`), partial file deleted on violation; stored under a server-generated random name — the client filename never reaches the filesystem; sha256 recorded; duplicate content refused. | **TESTED** (`test_upload_rejections`, `test_upload_size_limit`) |
| Content checks | protobuf decode, `onnx.checker`, **external-data tensors rejected** (could reference arbitrary server paths), **custom operator domains rejected**, opset 7–21, single fixed-size float32 NCHW input, output shape matches the task, labels match class count, test inference must be finite. Metadata class names parsed with `ast.literal_eval` (never executed). | **TESTED** (`test_contract_rejections`) |
| Rejected files | Kept as `validation_failed` (audit trail), can never be validated, approved or deployed. | **TESTED** |
| Simulation first | Approval requires `simulation_validated`; validation needs a real SITL recording (no synthetic frames passed off as evidence); deployment to hardware requires ADMIN + explicit `allow_hardware`; hardware never runs models on the server. | **TESTED** (`test_upload_validate_approve_deploy_lifecycle`, `test_validate_without_simulation_recording_is_refused`, `test_deployed_model_runs_on_simulated_feed`) |
| Companion download | Only approved/deployed models; ADMIN/OPERATOR; audited; `X-Model-SHA256` header; `companion/run_inference.py --sha256` refuses a mismatching file. | **TESTED** (download) / IMPLEMENTED (companion check) |
| Parser attack surface | ONNX Runtime parses uploaded files in the backend process. A crafted model exploiting an ORT parser bug is a residual risk, limited to ADMIN uploaders. | **OPEN** — recommended: run validation in a separate low-privilege process/container. |
| Licence | Bundled YOLOv8n is AGPL-3.0; weights are not committed (fetched with a pinned sha256). | IMPLEMENTED |

## 5. Runtime safety (8.3, 8.4)

| Control | Implementation | Status |
|---|---|---|
| Automatic commands go through every existing gate | RTH/GOTO/LAND are issued via `CommandService.execute` (telemetry freshness, airborne, pilot-override refusal, hardware flight permission, NFZ check for GOTO, audit). | **TESTED** (`test_service_tick_records_events_and_commands`, `test_command_refusal_is_recorded`) |
| Attributable system actor | Per-organization service account `Safety Monitor (system)`, `active=false`: cannot log in, a validly signed token for it is refused. | **TESTED** (`test_system_actor_cannot_log_in`) |
| Never act on stale data | Position older than `GEOFENCE_TELEMETRY_MAX_AGE_S` (3 s) → "cannot verify" warning, no command. | **TESTED** (`test_stale_telemetry_never_triggers_action`) |
| Real aircraft | Automatic RTH **off** for hardware by default (`GEOFENCE_AUTO_RTH_HARDWARE=false`): alert only, pilot acts. | **TESTED** (`test_hardware_is_alert_only_by_default`) |
| No command storms | One command per breach, at most 3 RTH attempts (one per grace period), none while already returning. | **TESTED** (`test_rth_retries_are_bounded`) |
| Policy changes | ADMIN only, bounded values (grace 0–60 s, reserve < trigger…), audited old/new. | **TESTED** (`test_recovery_policy`) |
| Landing sites | ADMIN/OPERATOR; cannot be created inside an NFZ/exclusion or outside the inclusion fence; audited. | **TESTED** (`test_landing_site_crud_and_zone_guard`) |
| Link loss | The ground station cannot command a vehicle it cannot reach: the vehicle's own failsafe (PX4 `COM_DL_LOSS_T` / ArduPilot `FS_GCS_ENABLE`) is what acts; Drone MatrX alerts and computes the nearest site. Uploading rally points to the vehicle is not implemented. | **OPEN** (documented limitation) |

## 6. Infrastructure

| Item | State | Status |
|---|---|---|
| MinIO | `bitnamilegacy/minio:2025.4.22` (archived image — upstream images were withdrawn); ports bound to `127.0.0.1`; dev credentials in compose defaults. | **OPEN** — production must use a maintained image and real secrets (`MINIO_ROOT_USER/PASSWORD`, `MINIO_ACCESS_KEY/SECRET_KEY`). |
| Secrets with dev defaults | `SIGNED_URL_SECRET`, `MINIO_*`. | **OPEN** — must be set per deployment; rotating `SIGNED_URL_SECRET` revokes all links. |
| MediaMTX RTSP | `127.0.0.1:8554` published for backend inference; reading requires the `dmx-backend` credentials. Verified live: the perception worker reads the SITL camera over it. | **TESTED** (live) |
| RTSP credentials on the command line | The perception worker passes `rtsp://user:pass@…` to ffmpeg, so the backend's relay credentials are visible to other local users in the process list. | **OPEN** — dev credentials only today; production should use a read-only relay user and pass credentials without the command line (e.g. an ffmpeg protocol whitelist with a local proxy, or MediaMTX IP-restricted read). |
| MediaMTX WebRTC host | `MEDIAMTX_WEBRTC_HOSTS` must contain an address the browser can reach; a stale LAN IP silently breaks video (seen during this sprint). | **OPEN** (operational) — documented in the README. |

## 7. Not done / out of scope

* No antivirus / sandbox scanning of uploaded models (see §4).
* No per-link revocation list.
* No penetration test by a third party.
