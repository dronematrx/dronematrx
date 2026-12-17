---
title: Deployment
slug: /developer/deployment
---

## What has to run

| Service | Needed | Started by |
|---|---|---|
| PostgreSQL 16 with PostGIS, TimescaleDB and pgcrypto | always | `docker-compose.yml` (`db`) |
| NATS 2.10 with JetStream | for live telemetry over the bus, and simulation | `docker-compose.yml` (`nats`) |
| Object storage (S3) | for reports and exports, or set `STORAGE_BACKEND=local` | `docker-compose.yml` (`minio`) |
| Backend | always | `uvicorn` |
| Web application | for the user interface | static files |
| Simulation host and MediaMTX | for simulation and video | `docker-compose.sim.yml` |

On a Windows laptop, `start-dronematrx.ps1` starts the services, the backend and the web application together; `-Simulation` adds the simulator.

## Backend

```bash
cd backend
pip install -r requirements.txt
alembic upgrade head
uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips <address of your proxy>
```

Run **one** worker: rate limits, the WebSocket stream and the fleet runtime live in the memory of the process. `--forwarded-allow-ips` matters, because limits and the audit log use the address of the client.

### Settings

Set them as environment variables or in `backend/.env`.

| Variable | Meaning |
|---|---|
| `ENVIRONMENT` | `production` makes the backend refuse to start with a published development secret |
| `DATABASE_URL` | `postgresql+psycopg2://user:password@host:5432/name` |
| `JWT_SECRET`, `SIGNED_URL_SECRET` | Random values of at least 32 characters. Generate with `openssl rand -hex 32` |
| `CORS_ORIGINS` | JSON list of web origins that may call the API, for example `["https://ops.example.com"]` |
| `NATS_URL` | `nats://user:password@host:4222`. `NATS_ENABLED=false` runs without the bus |
| `STORAGE_BACKEND` | `minio` or `local`. For MinIO: `MINIO_ENDPOINT`, `MINIO_ACCESS_KEY`, `MINIO_SECRET_KEY`, `MINIO_SECURE` |
| `PUBLIC_API_BASE` | Public address of the backend, used in download links of the web application |
| `TELEMETRY_SIMULATOR_ENABLED` | `false` switches the moving demo fleet off |
| `DETECTION_TEST_FIXTURES` | `false` in production: no generated test detections |
| `SIMHOST_URL` | Address of the simulation host |

Limits of the public API, with their defaults:

| Variable | Default |
|---|---|
| `PUBLIC_API_RATE_PER_MIN`, `PUBLIC_API_ORG_RATE_PER_MIN` | 120 per credential, 600 per organization |
| `PUBLIC_API_SENSITIVE_PER_MIN` | 20: planning, mission control, report generation, key management |
| `PUBLIC_API_AUTH_FAILURES_PER_MIN` | 30 refused credentials per address |
| `API_KEY_MAX_PER_ORG` | 50 active keys |
| `STREAM_MAX_CONNECTIONS_PER_CREDENTIAL`, `STREAM_MAX_CONNECTIONS_PER_ORG` | 10, 100 |
| `STREAM_PING_INTERVAL_S`, `STREAM_IDLE_TIMEOUT_S` | 20, 45 |

### Reverse proxy

Terminate TLS in front of the backend; API keys must never travel over plain HTTP outside your own computer. The proxy has to pass WebSocket upgrades. For nginx:

```nginx
location / {
    proxy_pass http://127.0.0.1:8000;
    proxy_http_version 1.1;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection "upgrade";
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $remote_addr;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_read_timeout 75s;   # longer than the 20 s heartbeat
}
```

### First administrator

`python scripts/seed.py` creates the demo organization with its accounts. Their default password is public: set `SEED_PASSWORD` before you run it on a server.

## Web application

```bash
cd frontend
npm ci
VITE_API_BASE_URL=https://api.example.com VITE_WS_BASE_URL=wss://api.example.com npm run build
```

Serve `frontend/dist` as static files, with compression, and answer unknown paths with `index.html`. The addresses are fixed at build time. The page must be served over HTTPS for offline use.

## Simulation host

```bash
docker compose -f docker-compose.yml -f docker-compose.sim.yml up -d --build simhost
curl http://localhost:8100/health
```

The first build compiles PX4 and takes 20 to 40 minutes. Give Docker at least 8 GB of memory. Up to 8 drones fly in a Gazebo world, up to 16 with the lighter SIH physics. The host has no authentication: keep port 8100 inside your network.

### Try it

With the simulation host running and `DMX_URL` and `DMX_API_KEY` set as in [Getting started](./getting-started.md#4-create-an-api-key):

```python file=examples/simulate.py
```

## Upgrading

1. Back up the database: `pg_dump -Fc`.
2. Install the new version and its requirements.
3. `alembic upgrade head`, then restart the backend.
4. Deploy the new web application.

`/api/v1` stays compatible: fields and events are added, not removed or renamed. A change that breaks clients gets a new version.

Migrations can be undone one step at a time with `alembic downgrade -1`. Undoing the API key migration deletes all keys.

## Monitoring

- `GET /health` answers without a credential.
- **Settings → System Health** in the web application shows every service.
- The log has one line per public API request with the request id, the credential's public prefix, the status and the duration. Keys and tokens are not logged.

## This documentation

It is a static site. To read it locally:

```bash
docker compose --profile docs up -d --build docs   # http://localhost:3001
```

Or with Node.js: `cd docs-site && npm ci && npm start`.

To publish it on GitHub Pages, enable Pages (*Settings → Pages → Source: GitHub Actions*) and run the workflow **Publish documentation** by hand. It is not published automatically.
