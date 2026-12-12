# Drone MatrX: Sprint 7 Report (Replay & Reporting)

| | |
|---|---|
| **Sprint** | Sprint 7: Replay & Reporting |
| **Date** | 12 December 2026 |
| **Code** | branch `sprint-7-8` (built together with Sprint 8) |
| **Status** | All four items **TESTED**. Replay video sync is verified at the logic level; the real SITL mission used for the evidence has no recorded video. |
| **Evidence** | 8 screenshots in [`screenshots/`](screenshots/), a sample report in [`evidence/sample_report/`](evidence/sample_report/), 2 screen recordings (kept locally, not in the repository) |
| **Technical reports** | [Plan](SPRINT_7_8_IMPLEMENTATION_PLAN.md) · [Progress](SPRINT_7_8_PROGRESS.md) · [Tests](SPRINT_7_8_TEST_REPORT.md) · [Benchmarks](SPRINT_7_8_BENCHMARK_REPORT.md) · [Security](SPRINT_7_8_SECURITY_REPORT.md) |

## 1. Summary

After Sprint 6 an operator could fly and watch a fleet live, but once a mission
ended nothing could be reviewed or handed over. Sprint 7 adds:

| # | Feature | Status |
|---|---|---|
| 7.1 | **Mission replay.** Map tracks for every drone, the event log and detections on one clock, with video kept in sync. | **TESTED** |
| 7.2 | **Mission reports** in PDF, JSON (with a published JSON Schema) and CSV, generated in the background. | **TESTED** (< 90 s target met; see the benchmark report) |
| 7.3 | **Object storage** (MinIO, S3-compatible) with **signed download links valid 7 days**; an expired or altered link returns **403**. | **TESTED** |
| 7.4 | **Clip export** (MP4 with picture-in-picture of a second camera) and **PNG snapshot** export, with progress and cancel. | **TESTED** |

## 2. Replay (7.1)

**Where:** Missions → a mission → **Replay** (`/missions/:id/replay`).

- The backend (`app/services/replay/`) builds one dataset per mission: the
  TimescaleDB telemetry of every drone, the flight events and the detections.
  Missions flown in the simulator that never wrote telemetry fall back to the
  simulator's recorded track; the source is labelled `sitl_track`.
- The frontend's `ReplayClock` drives everything from one time value. Supported
  speeds are 0.25×, 0.5×, 1×, 2×, 4×, 8× and 16×. You can scrub, or click an event
  to jump to it.
- **Video sync:** each video player compares its position with the clock. If it is
  more than **100 ms** off, it seeks back to the clock. The drift (Δ) is shown on
  screen. This rule is unit-tested; see the limitation in §6.

Screenshots: `01_replay_loaded`, `02_replay_playing_8x`, `03_replay_scrubbed_t150`,
`04_replay_event_seek`.

## 3. Reports (7.2)

**Where:** Replay → **Report** tab, and the **Reports** page.

- A report is a background job (queued → running → ready or failed), so the API
  never blocks.
- **JSON:** `mission_report.json`. It is validated against
  `mission_report.schema.json` before it is stored; a report that fails
  validation is marked failed, not delivered.
- **CSV:** `drones.csv`, `telemetry.csv`, `events.csv`, `detections.csv`.
- **PDF:** built with ReportLab: summary, per-drone table, event log and
  detections. Any text a user typed is escaped first (security finding F1).
- **Speed:** the real 3-drone SITL mission produced its report in **3.4 s**. For
  the 10-drone × 1-hour seeded mission, see the
  [benchmark report](SPRINT_7_8_BENCHMARK_REPORT.md).

A real sample report, downloaded through its signed links, is in
[`evidence/sample_report/`](evidence/sample_report/). Screenshots:
`05_report_options`, `06_report_ready_signed_links`, `08_reports_page`.

## 4. Storage and signed links (7.3)

- Artefacts go to **MinIO** (`bitnamilegacy/minio:2025.4.22`, bound to
  localhost) or, with no MinIO configured, to a local directory behind the
  same interface (`app/services/storage/`).
- `POST /missions/reports/{id}/links` returns a **signed URL valid 7 days**. The
  link needs no login, which makes it shareable. It is bound to one object, and
  its signature covers the expiry time.
- **Expired or altered link → 403.** Links from another organization's report are
  refused, and every link issued is written to the audit log.

## 5. Clip and snapshot export (7.4)

**Where:** Replay → **Export** tab (`07_export_panel`).

- The operator chooses a time window, a main camera, an optional
  picture-in-picture (PiP) camera and a corner. The backend fetches the DVR
  segments from MediaMTX and uses ffmpeg (bundled via `imageio-ffmpeg`) to make an
  H.264 MP4 or a PNG snapshot. It reports progress and stores the result in object
  storage behind a signed link.
- **Cancel** stops ffmpeg straight away. The job's private temp directory is
  always removed. A bug that left it behind on Windows was found and fixed
  (security F6).

## 6. Limitations

- Replay video sync was not exercised end-to-end on the SITL mission used for the
  evidence, because that mission has no DVR recording. Recording on live feeds was
  itself broken until this sprint (fixed; security F8).
- Clip-export timings use synthetic test video, not real DVR footage over the
  network.
- Recordings (`.webm`) are kept locally and are not pushed to GitHub.

## 7. Where the code lives

| Area | Path |
|---|---|
| Replay dataset | `backend/app/services/replay/`, `backend/app/api/routes/replay.py` |
| Reports (JSON, schema, CSV, PDF) | `backend/app/services/reports/` |
| Storage, signed links | `backend/app/services/storage/` |
| Clip/snapshot export | `backend/app/services/exports/` |
| Background jobs | `backend/app/services/jobs.py` |
| Migration | `backend/alembic/versions/f3c7a9d2b501_sprint7_8.py` |
| Tests | `backend/tests/test_sprint7_replay_reports.py`, `test_sprint7_exports.py`, `frontend/src/__tests__/replay.test.ts` |
