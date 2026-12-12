# Sprint 7 & 8 — Benchmark Report

Measured 2026-12-12 with `backend/scripts/bench_sprint7_8.py`. Raw results are in
[`documents/sprint7/benchmarks.json`](benchmarks.json) and
[`documents/sprint8/benchmarks.json`](../sprint8/benchmarks.json).

**Host:** Windows 11 laptop, AMD Ryzen (family 25, model 80), 12 logical CPUs,
no GPU used. Software: Python 3.10.11, ONNX Runtime 1.23.2 (CPU provider), and
PostgreSQL / TimescaleDB in Docker.

**Honesty rules:**
- Every number below was measured on this laptop.
- **Jetson Nano and Raspberry Pi 4 were not available.** No figures are given for
  them, and none are estimated.
- Laptop numbers are labelled **PROVISIONAL**: an x86 laptop is not representative
  of ARM companion computers.

## 1. Results against the targets

| Requirement | Target | Measured | Result |
|---|---|---|---|
| 7.2 Report generation, large mission (10 drones × 1 h) | < 90 s | **0.60 s** (JSON + schema 0.08 s, CSV 0.11 s, PDF 0.40 s) | **PASS** |
| 7.1 Replay dataset build, same mission | — | 1.1 s | — |
| 7.1 Replay frame interpolation, all 10 drones | well under one display frame | 2.9 ms per frame | **PASS** |
| 7.4 5-minute 720p clip with picture-in-picture | — | 26.6 s (11.3× real time), 97.6 MB | — |
| 7.4 PNG snapshot with picture-in-picture | — | 0.11 s | — |
| 7.4 Cancel → ffmpeg exit | — | 54 ms | — |
| 8.1 YOLOv8n ONNX, laptop CPU | — | 17.5 FPS (p50 56.7 ms, p95 61.8 ms), model load 65 ms | **PROVISIONAL** |
| 8.1 Jetson Nano | 5 FPS | — | **NOT TESTED** |
| 8.1 Raspberry Pi 4 | 2 FPS | — | **NOT TESTED** |
| 8.3 Geofence breach detection | < 1 s | ≤ 1 tick of 1 s by design; 100 drones × 21 zones evaluated in p95 13.4 ms, max 20.7 ms per tick | **PASS** |
| 8.3 Breach → RTL on PX4 SITL | 5 s grace, then RTL | detection 3.5 ms after the frame, grace 5.05 s, PX4 in RTL 1.0 s after the command (see the test report) | **PASS** |
| 8.4 Nearest feasible landing site (1 000 sites, 21 zones) | < 100 ms | p50 1.7 ms, p95 2.0 ms, **max 8.5 ms** | **PASS** (after fix, §4) |

## 2. Sprint 7 details

**Dataset:**
- A seeded mission: 10 drones flying for 3,600 s at 1 Hz, giving 35,981 telemetry
  samples, 63 events and 200 detections.
- It was written to TimescaleDB inside a transaction (5.4 s), then rolled back.

**Report:**
- The PDF is 62 KB; the four CSV files total 3.3 MB.
- The report runs as a background job, so the API stays responsive meanwhile.
- The real 3-drone SITL mission took 3.4 s end to end. That time includes the job
  queue and uploading to MinIO.

**Clip export:**
- Input: two synthetic 300 s 1280×720 @ 30 fps H.264 sources (`testsrc2` and
  `smptebars`).
- Encoder: libx264 `veryfast`, CRF 23.
- Fetching the DVR recording from MediaMTX is **not** included in the timing.
- The encode needs a few hundred MB of free RAM. Two benchmark attempts failed
  inside x264 ("Generic error in an external library") while the same process held
  the 10-drone dataset in memory, with about 1.6–2.5 GB of RAM free on the laptop.
- The script now runs each section in its own process. The identical ffmpeg
  command also succeeded when run on its own.
- In production, export jobs run in the API process. On a host this short of
  memory, a failed encode is reported as a failed job (status `failed`).

## 3. Sprint 8 details

**ONNX inference:**

| Threads | FPS | p50 total | p95 total | inference p50 | preprocess p50 |
|---|---|---|---|---|---|
| all (12) | 17.47 | 56.7 ms | 61.8 ms | 42.3 ms | 12.7 ms |
| 4 | 14.45 | 68.8 ms | 73.3 ms | 54.5 ms | 12.8 ms |
| 2 | 10.80 | 94.2 ms | 105.9 ms | 79.8 ms | 12.3 ms |

- Each configuration ran 60 times on a 640×640 input.
- The CUDA and DirectML providers are not installed, so they were skipped and
  the CPU provider was used, as designed.
- **Sanity check** on `bus.jpg` at confidence 0.5: 3 persons (0.87–0.90) and
  the bus (0.84), which is reported as the platform class `vehicle`.
- **Simulation validation:** on 12 frames of a SITL camera recording, through
  the model-management API, the model ran at 13.96 FPS with p95 79.6 ms.

**Running on a device:**

```
python companion/run_inference.py --benchmark --target jetson   # or rpi
```

The script reports which provider it actually used. On the laptop it falls back
to the CPU.

## 4. Problem found by the benchmark and fixed

The first run measured a **135 ms** worst case for landing-site selection,
against the 100 ms target.

- **Cause:** the query point lay inside a no-fly zone, so the direct path to
  every one of the 1,000 sites crossed it. Each site was rejected only after a
  separate geometry check.
- **Why it matters:** this is a realistic worst case, and exactly when a recovery
  divert is needed.
- **Fix:** `nearest_feasible` now checks candidates nearest-first in vectorised
  chunks of 64 (shapely 2). The rejection reasons are identical.
- **Results:** the worst case fell to 8.5 ms; the usual case is unchanged (about
  1.7 ms).
- **Regression test:**
  `test_nearest_site_worst_case_drone_inside_nfz_is_fast_and_unchanged`.
- The before-fix numbers are kept in `sprint8/benchmarks.json`
  (`safety_before_fix`).

## 5. How to reproduce

```bash
cd backend
# PostgreSQL/TimescaleDB must be running (docker compose up -d db)
venv/Scripts/python scripts/bench_sprint7_8.py                 # all sections, writes both JSON files
venv/Scripts/python scripts/bench_sprint7_8.py --section onnx  # one section, prints JSON
```

The available sections are `replay_and_report`, `clip_export`, `onnx` and
`safety`. On a machine with a nearly full system drive, set `TMP`/`TEMP` to
another drive: the clip section writes about 400 MB of temporary video.
