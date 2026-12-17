---
title: Architecture
slug: /developer/architecture
---

Drone MatrX plans missions for several drones, flies them in a simulator or on real aircraft, shows them live, and reports on them. This page explains the parts, how data moves between them, and where to find them in the code.

## Overview

```text
  Web application            Your application
  (React, /frontend)         (API key)
        │ internal REST            │ /api/v1 REST
        │ /ws/telemetry            │ /api/v1/stream
        ▼                          ▼
  ┌───────────────────────────────────────────────┐
  │ Backend (FastAPI, /backend), one process      │
  │                                               │
  │ missions and planning     fleet runtime       │
  │ command service           safety monitor      │
  │ simulation orchestrator   perception worker   │
  │ reports, analytics        notifications       │
  └───┬──────────────┬───────────────┬────────────┘
      │              │               │
 PostgreSQL 16   NATS JetStream   MinIO (S3)      MediaMTX
 PostGIS,        telemetry,       report files,   video relay
 TimescaleDB     state, alerts    exports            ▲
                     ▲                               │
          ┌──────────┴────────────┬──────────────────┘
          │                       │
   Simulation host          Hardware bridge (/hwbridge)
   (/sim: Gazebo + PX4)     ArduPilot over MAVLink
```

| Part | Job |
|---|---|
| **Backend** | All rules: authentication, permissions, mission states, planning, safety checks, commands. Clients never talk to a drone, the database or the storage directly |
| **PostgreSQL** | Missions, users, zones (PostGIS), and telemetry as a TimescaleDB hypertable |
| **NATS JetStream** | Carries telemetry, state, alerts and detections from drones to the backend; keeps them for 24 hours |
| **MinIO** | Report and export files. Downloads go through the backend |
| **Simulation host** | Optional. PX4 autopilots in Gazebo, or with PX4's lighter built-in physics (SIH) |
| **Hardware bridge** | Optional. Runs on the operator's laptop next to real aircraft. Commands need a permission that a person gives for a limited time |
| **MediaMTX** | Optional. Live video by WebRTC |

## A mission from draft to report

```text
draft ─► planning ─► validating ─► armed ─► active ─► completed
  └──────────┴────────────┴──────────┴─────────┴────► aborted
```

1. **Configure.** Template, area, flight parameters, drones, constraints. Each section is validated when it is saved.
2. **Plan.** The area is cut into tasks. CBBA, an auction algorithm, distributes them over the drones, considering distance, battery and sensors.
3. **Validate.** PostGIS checks the routes against no-fly zones and geofences; battery, altitude and coverage are checked too. A mission with an error cannot be armed.
4. **Fly.** A simulation mission starts PX4 autopilots that fly the planned routes. A live mission commands the assigned drones.
5. **Watch.** Once a second the safety monitor compares every position with the zones. After a violation and a grace period of 5 seconds it orders a simulated drone to return. For real aircraft it only alerts, unless that is explicitly configured.
6. **Report.** Telemetry, events and detections become a replay and a PDF, JSON and CSV report.

"Paused" is not a mission status. A paused mission is still `active`; the API reports what happens right now in `execution_state`: `not_started`, `starting`, `running`, `paused`, `finished` or `failed`.

## Live data

```text
drone ─► NATS ─► telemetry manager ─┬─► /api/v1/stream    one message per measurement
                                    ├─► /ws/telemetry     batches of 100 ms for the web application
                                    └─► TimescaleDB       replay, history, analytics
```

Events on the public stream are not produced separately. They are projections of rows the platform writes anyway (missions, state history, flight events, simulation events), sent after the transaction has been committed. So an event is never sent for a change that is rolled back, and the event list in the REST API and the stream agree.

## The public API

`/api/v1` is an application of its own inside the backend (`backend/app/api/v1`), with its own OpenAPI document, error format and limits. It contains no business rules: it calls the same services as the web application.

| File | Content |
|---|---|
| `api/v1/missions.py`, `fleet.py`, `detections.py`, `reports.py`, `keys.py` | Endpoints |
| `api/v1/deps.py` | Credentials, permissions, rate limits |
| `api/v1/errors.py` | The single error format; removes addresses and paths from messages |
| `api/v1/stream.py`, `websocket/public_stream.py` | The WebSocket endpoint, and the hub that distributes messages |
| `services/api_keys.py`, `services/public_events.py` | Key life cycle; events |

### Security

- **Keys** are `dmx_<id>_<secret>` with 256 random bits. Only a SHA-256 hash is stored. They expire, can be revoked at once (open streams are closed) and rotated with an overlap.
- **A key acts for the person who created it**, with the lower of the two roles, and stops working when that person is deactivated. It is never ADMIN, and cannot manage keys.
- **Organizations are separated** in every query. Foreign resources look as if they did not exist.
- **Audit log:** creating, rotating and revoking keys, every change made through the API, refused writes and every report download, with the key that did it.
- **Guessing is limited:** 30 refused credentials per address and minute.

## Repository

| Directory | Content |
|---|---|
| `backend/app/api/routes` | Internal endpoints of the web application |
| `backend/app/services` | Business logic, one package per area |
| `backend/app/models`, `backend/alembic` | Tables and migrations |
| `backend/tests` | Tests; they need PostgreSQL and NATS |
| `frontend/src` | Web application (React, TypeScript, Zustand, Leaflet) |
| `frontend/e2e` | Browser tests (Playwright) |
| `sim`, `hwbridge`, `video`, `companion` | Simulation host, hardware bridge, video tools, on-board inference script |
| `docs-site` | This documentation |
| `documents` | Plans, test reports and measurements of each sprint |

## Known limits

- The backend runs as **one process**. Rate limits, the stream and the fleet runtime keep their state in memory, so several workers would each have their own.
- An organization has exactly **one fleet**.
- A mission with real aircraft cannot be started, paused or cancelled through the API.
- Detections come from models running on simulated camera feeds on the server. The on-board script has not been tested on a companion computer.
