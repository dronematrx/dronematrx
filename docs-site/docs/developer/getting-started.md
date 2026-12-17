---
title: Getting started
slug: /developer/getting-started
---

Run Drone MatrX on your own computer, create an API key and plan a first mission through the API. The commands on this page are executed on a clean machine by the CI workflow, so they work as written.

## 1. What you need

- [Docker](https://docs.docker.com/get-docker/) with Compose
- Python 3.10 or newer
- Node.js 20 or newer (only for the web application)
- Git, and about 3 GB of free disk space

The simulator is optional and needs more; see [Deployment](./deployment.md#simulation-host).

## 2. Start the services

From the root of the repository:

```bash ci
docker compose up -d --build --wait db nats minio
```

This starts PostgreSQL with PostGIS and TimescaleDB (port 5433), the NATS message bus (4222) and object storage for report files (9000).

## 3. Start the backend

```bash ci
cd backend
python -m venv venv
source venv/bin/activate          # Windows: venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
alembic upgrade head              # creates the tables
python scripts/seed.py            # demo organization, users, 8 drones, zones and missions
```

```bash ci=background
uvicorn app.main:app --port 8000
```

Check it from a second terminal:

```bash ci
curl -f http://localhost:8000/health
```

The demo drones are moved by a built-in generator, so there is live telemetry at once. The API reference of the running server is at `http://localhost:8000/api/v1/docs`.

:::note
The web application uses internal routes outside `/api/v1`. They change without notice. Build only on `/api/v1`.
:::

## 4. Create an API key

In the web application (next step), an administrator opens **Settings → API Keys → New key**. Or with `curl`, signed in as the demo administrator:

```bash ci
export DMX_URL=http://localhost:8000
export DMX_TOKEN=$(curl -sf "$DMX_URL/auth/login" -H "Content-Type: application/json" \
  -d '{"email":"admin@dronematrx.com","password":"DroneMatrx@2026"}' \
  | python -c 'import json,sys; print(json.load(sys.stdin)["access_token"])')
export DMX_API_KEY=$(curl -sf "$DMX_URL/api/v1/api-keys" -H "Authorization: Bearer $DMX_TOKEN" \
  -H "Content-Type: application/json" -d '{"name":"Quick start","role":"OPERATOR","expires_in_days":1}' \
  | python -c 'import json,sys; print(json.load(sys.stdin)["data"]["api_key"])')
```

The key is shown only in this answer. The server stores a hash, so it cannot show it again. Keep keys out of source code, URLs and logs.

The seeded accounts and their password are published in this repository. Use them only on your own computer.

## 5. First requests

```bash ci
curl -f "$DMX_URL/api/v1/me" -H "X-API-Key: $DMX_API_KEY"
```

```python file=examples/quickstart.py
```

```bash ci
pip install requests
python ../docs-site/examples/quickstart.py
```

To fly a mission in the simulator and download its report, continue with [`simulate.py`](./deployment.md#try-it). For live data, see [WebSocket](./websocket.md).

## 6. Start the web application

```bash
cd frontend
npm install
cp .env.example .env
npm run dev
```

Open `http://localhost:5173` and sign in with `operator@dronematrx.com` (the password is the one in step 4). The [operator handbook](../handbook/introduction.md) explains every page.

## If something does not work

| Symptom | Cause |
|---|---|
| `docker compose` reports that port 5433, 4222 or 9000 is in use | Another program uses it. Stop that program, or change the left number of the port in `docker-compose.yml` and the matching setting in `backend/.env` |
| `alembic` cannot connect | The database is still starting. `docker compose ps` must show it as healthy |
| `401 INVALID_API_KEY` | The key was not copied completely |
| `403 FORBIDDEN` | The role of the key is too low for this request |
| The web application stays on the login page | The address of the page is not in `CORS_ORIGINS` (`backend/.env`) |
