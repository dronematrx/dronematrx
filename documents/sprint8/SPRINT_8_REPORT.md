# Drone MatrX: Sprint 8 Report (Perception & Geofence Enforcement)

| | |
|---|---|
| **Sprint** | Sprint 8: Perception & Geofence Enforcement |
| **Date** | 12 December 2026 |
| **Code** | branch `sprint-7-8` (built together with Sprint 7) |
| **Status** | Geofence enforcement, model management, landing sites and recovery policies are **TESTED**, the geofence on real PX4 SITL. ONNX YOLOv8n is **TESTED on laptop CPU only**. Jetson / Raspberry Pi: **NOT TESTED**. Crop-stress detection: **BLOCKED**. |
| **Evidence** | 10 screenshots in [`screenshots/`](screenshots/), 3 JSON run records in [`evidence/`](evidence/), 4 screen recordings (kept locally, not in the repository) |
| **Technical reports** | in `documents/sprint7/`: [Plan](../sprint7/SPRINT_7_8_IMPLEMENTATION_PLAN.md) · [Progress](../sprint7/SPRINT_7_8_PROGRESS.md) · [Tests](../sprint7/SPRINT_7_8_TEST_REPORT.md) · [Benchmarks](../sprint7/SPRINT_7_8_BENCHMARK_REPORT.md) · [Security](../sprint7/SPRINT_7_8_SECURITY_REPORT.md) |

## 1. Summary

| # | Feature | Status |
|---|---|---|
| 8.1 | **On-board style perception:** YOLOv8n exported to ONNX, run with ONNX Runtime with automatic fallback to CPU | **TESTED** (laptop CPU) |
| 8.1 | Jetson Nano / Raspberry Pi 4 numbers | **NOT TESTED**: no devices; no figures are claimed |
| 8.1 | Crop-stress detection | **BLOCKED**: no trained model or labelled data; only the interface exists |
| 8.2 | **Model management:** upload → structural check → validation on simulator footage → approval → deployment to simulated drones first | **TESTED** |
| 8.3 | **Geofence enforcement:** 1 Hz monitor, breach detected < 1 s, 5 s grace, then automatic return-to-home | **TESTED** on PX4 SITL and live through the UI |
| 8.4 | **Safe landing sites** and **recovery policies** (link loss, low battery) | **TESTED** (unit/API level; not flown on SITL this sprint) |

## 2. Perception (8.1)

- `app/services/perception/`: preprocessing (letterbox), ONNX Runtime session,
  execution-provider choice (CUDA / TensorRT if present, else CPU), and NMS
  post-processing.
- The **perception worker** (`app/services/perception_worker.py`) reads each
  deployed simulated drone's camera from MediaMTX over RTSP at 2 FPS. Its
  detections enter the same detection pipeline as Sprint 6.
- **Sanity check:** at confidence 0.5 the standard `bus.jpg` image gives 3 persons (0.87–0.90) and the bus (0.84), which the label contract maps to the platform class `vehicle`.
- `companion/run_inference.py` is the script meant for a companion computer.
  `--target jetson` falls back to CPU on the laptop, as designed. **No device
  benchmarks were run.**
- **Crop stress:** `perception/crop_stress.py` defines the input/output contract,
  and the UI marks it **BLOCKED**.
- **Licence:** the YOLOv8n weights are AGPL-3.0. Commercial use needs a
  licence or a model under a permissive licence.

## 3. Model management (8.2)

**Where:** Settings → **Models** (screenshots `01a`, `02a`, `02b`).

1. **Upload:** size and type limits; the file is stored with a SHA-256.
2. **Structural validation:** the file must load in ONNX Runtime with the expected
   input and output shapes, and its labels must match the contract.
3. **Simulation validation:** the model runs on frames from a **SITL camera
   recording**. With no recording, validation is refused (`02a`).
   - Real run: 12 frames, 13.96 FPS, p95 79.6 ms on CPU
     ([`evidence/model_simulation_validation.json`](evidence/model_simulation_validation.json)).
   - There were 0 detections, because the simulated world contains no COCO
     objects. This proves the pipeline works, **not** the model's accuracy.
4. **Approval** by an authorised role.
5. **Deployment:** to simulated drones by default. Real aircraft need an explicit
   `allow_hardware`. The model is deployed to SIM-01 and SIM-02 (`02b`); the
   worker runs on SIM-01's camera.
6. **Thresholds** (confidence, IoU) are set per model.

## 4. Geofence enforcement (8.3)

**How it works** (`app/services/safety/monitor.py`):

- **Once a second**, the monitor checks every drone's latest position against
  its organization's exclusion and inclusion zones and the 120 m altitude
  ceiling.
- **On a breach,** it raises an alert at once and starts a **5 s grace period**,
  so the operator can correct course. If the drone is still in breach when the
  grace period ends, the monitor commands **RTL**. Every step goes to
  `flight_events` and the Mission Control **SafetyAlerts** banner: grace →
  commanding → accepted.
- **Stale position** (older than 3 s): the monitor raises an alert
  (`geofence_unverifiable`) and **never** sends a command based on old data.
- **Real aircraft are alert-only by default** (`GEOFENCE_AUTO_RTH_HARDWARE=false`).
  Automatic RTL is on for simulated drones only.
- Creating, editing, deleting or importing a geofence refreshes the monitor at
  once. Before this fix, a new zone could be enforced up to 5 s late (security F5).

**Results:**

| Run | Breach detected | Grace | Return home |
|---|---|---|---|
| PX4 SITL test (`test_sprint8_sitl_geofence.py`) | 3.5 ms after the telemetry frame | 5.05 s | PX4 mode RTL 1.0 s after the command; out of the zone 12.1 s later |
| Live through API + UI ([`evidence/live_geofence_demo.json`](evidence/live_geofence_demo.json)) | 0.69 s after the zone was created (0.415 s after the position frame) | about 6 s (first 1 Hz tick after 5 s) | RTH commanded 6.68 s, accepted 6.82 s, breach cleared 17.7 s |

Screenshots `07_live_breach_grace_alert`, `08_live_grace_expired_rth` and
`09_live_rtl_accepted_returning` show the live run.

## 5. Landing sites and recovery (8.4)

**Where:** Settings → **Recovery** (screenshots `03`–`05`).

- **Safe landing sites:** create, edit and delete them. A site inside an exclusion
  zone is refused. "Nearest feasible site" takes range and zones into account,
  and its target is under 100 ms. With 1 000 sites the worst case measures 8.5 ms.
  The benchmark first found 135 ms, for a drone inside a no-fly zone; that case was
  fixed and a regression test added.
- **Policies per organization:**
  - **link loss:** hold, then RTL or divert;
  - **low battery:** divert to the nearest feasible site, LAND on arrival, RTL
    if no site is feasible.
- Tested at unit/API level; not yet flown on PX4 SITL.

## 6. Limitations

- No Jetson or Raspberry Pi device was available: **NOT TESTED**.
- Crop-stress detection: **BLOCKED**.
- No real aircraft were flown. Automatic RTL on hardware is off by default and
  untested.
- Grace is "first 1 Hz tick at or after 5 s", so up to about 6 s.
- A new zone appears on the Mission Control map a few seconds after its alert,
  because of the map layer's refresh interval.
- Open security items:
  - the perception worker's RTSP credentials are visible on the ffmpeg command
    line;
  - `MEDIAMTX_WEBRTC_HOSTS` must contain the machine's current LAN IP.

## 7. Where the code lives

| Area | Path |
|---|---|
| Perception | `backend/app/services/perception/`, `perception_worker.py`, `companion/run_inference.py` |
| Model management | `backend/app/services/model_mgmt.py`, `backend/app/api/routes/models.py`, `backend/model_store/` |
| Geofence monitor, sites, policies | `backend/app/services/safety/`, `backend/app/api/routes/safety.py`, `flight_events.py` |
| Settings | `GEOFENCE_*`, `PERCEPTION_*` in `backend/app/core/config.py` |
| Tests | `backend/tests/test_sprint8_perception_models.py`, `test_sprint8_safety.py`, `test_sprint8_sitl_geofence.py` |
