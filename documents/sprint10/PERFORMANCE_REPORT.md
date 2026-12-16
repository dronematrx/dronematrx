# Drone MatrX: Performance Report (Sprint 10.3)

Date: 2026-12-16 · Branch `sprint-9-10`

All measurements were taken on one Windows 11 laptop (15 GB RAM), using a production
build served by `vite preview` and a local backend. They are not measurements of a
deployed server. The live-map figures use 16 simulated PX4 SIH drones (see
`SIMULATION_STRESS_REPORT.md`).

## 1. Status

| Requirement | Target | Result | Status |
|---|---|---|---|
| Lighthouse | > 90 | Every category ≥ 91 on all 10 audited pages; performance 96–100 (§3) | **TESTED** |
| Initial JS bundle | < 500 KB gzip | **80.7 KB gzip** (one 251.9 KB entry chunk); was 283 KB gzip in one 945 KB chunk before Sprint 10 | **TESTED** |
| Map with 16 drones | smooth | 60 fps, 0 long tasks over 60 s with 16 SIH drones streaming (§4) | **TESTED** (headless Chromium) |
| WebSocket batching | batch high-rate telemetry | `telemetry_batch` every 100 ms per organization; safety messages never batched (§5) | **TESTED** |

## 2. Bundle size and code splitting

Before Sprint 10 the app shipped one 945 kB JavaScript chunk (283 kB gzip), and the map,
replay and mission-control code loaded on every route. Every page route in `router.tsx`
is now `React.lazy`, so the first load fetches only the entry chunk; each page loads its
own chunk on first visit.

From `performance/vite_build_output.txt` (production build, 54 assets):

| Chunk | Size | gzip | Loaded |
|---|---|---|---|
| `index-*.js` (entry: router, stores, auth, shell) | 251.88 kB | 81.41 kB | always |
| `index-*.css` | 45.64 kB | 13.49 kB | always |
| `MissionControlPage-*.js` | 241.06 kB | 80.57 kB | `/mission-control` only |
| `Tooltip-*.js` (shared chunk with the Leaflet map library, used by the map pages) | 153.12 kB | 44.76 kB | pages with a map |
| `SettingsPage-*.js` | 57.57 kB | 15.13 kB | `/settings` |
| `AnalyticsPage-*.js` | 40.99 kB | 11.78 kB | `/analytics` |
| all other pages | 1–46 kB each | ≤ 13.6 kB | on visit |

`dist-lh/index.html` references exactly one script, the entry chunk: **80.7 KB gzip**
measured with gzip level 9, or 81.4 KB as Vite reports it.

## 3. Lighthouse

Lighthouse 12.8.2 (npm dev dependency, approved) through `frontend/scripts/lighthouse-audit.mjs`:
Playwright's Chromium signs in as the admin, then Lighthouse audits each page in the same
signed-in browser (storage reset disabled). The desktop preset is used for signed-in
pages; the landing and login pages are also audited with the default mobile preset
(simulated slow 4G and 4× CPU slowdown). Run at 2026-12-16 13:15 UTC against the e2e
database. Reports (HTML + JSON summary per page) are in `performance/lighthouse/`.

| Page | Form | Performance | Accessibility | Best practices | SEO | LCP | TBT | CLS |
|---|---|---|---|---|---|---|---|---|
| `/` (landing) | desktop | 97 | 100 | 96 | 92 | 1.2 s | 0 ms | 0.016 |
| `/` (landing) | mobile | 98 | 100 | 100 | 92 | 0.9 s | 160 ms | 0.036 |
| `/login` | desktop | 100 | 100 | 100 | 91 | 0.2 s | 0 ms | 0.002 |
| `/login` | mobile | 100 | 100 | 100 | 91 | 0.7 s | 0 ms | 0.012 |
| `/fleet` | desktop | 97 | 100 | 100 | 91 | 0.3 s | 0 ms | 0.106 |
| `/map` | desktop | 96 | 96 | 100 | 92 | 1.4 s | 0 ms | 0.059 |
| `/missions` | desktop | 100 | 100 | 100 | 91 | 0.5 s | 0 ms | 0.009 |
| `/analytics` | desktop | 100 | 100 | 100 | 91 | 0.6 s | 0 ms | 0.004 |
| `/reports` | desktop | 100 | 100 | 100 | 91 | 0.3 s | 0 ms | 0.002 |
| `/settings` | desktop | 100 | 95 | 100 | 91 | 0.3 s | 0 ms | 0.037 |

**Fixed because of the audit.** The first complete run scored accessibility 89 on `/map`
and 90–92 on `/reports`, `/settings` and `/analytics`. These were fixed:

- The closed navigation drawer was `aria-hidden` but its links could still take keyboard focus. It is now also `inert`; the same fix was applied to the landing-page menu.
- "Log out" had an `aria-label` that did not match its visible text "Logout". The label is now the visible text, "Log out".
- The notification bell's unread badge text was not part of its accessible name. The badge is now `aria-hidden`, and the button keeps "Notifications, N unread".
- The map compass had an `aria-label` without a role; it now has `role="img"`.
- Clickable coverage bars were `<rect aria-label>` without a role. They are now `role="button"`, keyboard-operable with Enter and Space, inside a `role="group"` chart.
- The map's mission `<select>` had no label; it is now linked to its "Mission" label.
- Reports' secondary text failed contrast (3.96:1); its opacity was raised from 0.7 to 0.85.

**An audit-script bug was also fixed:** the first version signed in inside a separate
incognito context, so every "signed-in" page was really audited as `/login`. The
script now uses the browser's default (persistent) context. Results from that first run
were discarded.

**Remaining findings (not fixed):**
- `uses-text-compression`: `vite preview` does not compress responses. The production web server must serve gzip or brotli.
- `robots-txt`: there is no `robots.txt`, and the SPA fallback returns HTML for it.
- The landing page's hero PNG could save about 760 KiB as WebP/AVIF or responsive sizes.
- `/fleet` has a layout shift of 0.106 when the drone list arrives.
- One colour-contrast item and one `label-content-name-mismatch` item remain on `/map` and `/settings`.
- **Run-to-run variation:** three runs of the landing page on desktop scored 87, 96 and 97 (LCP 1.3–1.5 s, mostly the hero image). Lighthouse scores on one machine vary by several points.

## 4. Live map with 16 drones

`frontend/scripts/map-perf.mjs` opens the signed-in `/map` page of the production build
in headless Chromium while 16 PX4 SIH drones are flying a mission, and measures for 60 s.
Result file: `performance/map_perf_16_drones.json`.

| Metric | Value |
|---|---|
| Animation frames | **60 fps** (requestAnimationFrame) |
| Long tasks (> 50 ms) | **0** |
| WebSocket frames | 15.1 /s (telemetry batches 2.8/s, ORCA 5/s, comms 5/s, others) |
| Telemetry samples | 30.5 /s, 10.8 samples per batch on average |
| WebSocket traffic | 124 KB/s |
| Map layers | 34 vector paths (drone markers, routes, AOI) |
| JS heap | 10.3 MB → 13.9 MB over 60 s |

The batch rate is below the 10 batches/s ceiling because simhost publishes PX4 telemetry
at 2 Hz per drone (about 1.8 Hz measured in TimescaleDB). Headless Chromium on a fast
laptop is a best case; a weaker operator machine was not tested.

## 5. WebSocket telemetry batching

`backend/app/websocket/fanout.py`. Telemetry samples are buffered per organization and
flushed every `TELEMETRY_BATCH_MS` (default 100 ms) as one `{"type": "telemetry_batch"}`
message. Every sample keeps its own timestamp; nothing is averaged. At 16 drones × 10 Hz
that is 10 messages/s per client instead of 160. The buffer is bounded
(`TELEMETRY_BATCH_MAX` = 5000): on overflow the oldest samples are dropped and counted.
Commands, safety alerts and notifications are never batched. The fan-out is also
organization-scoped, which fixed the tenant leak found in the audit
(`SECURITY_REPORT.md`). Tests: `backend/tests/test_sprint10_fanout.py`.

## 6. How to reproduce

```bash
# backend for the audit (e2e database, own NATS durables)
cd backend
DATABASE_URL=postgresql+psycopg2://dronematrx:dronematrx@localhost:5433/dronematrx_e2e \
NATS_CONSUMER_TAG=e2e PERCEPTION_WORKER_ENABLED=false CORS_ORIGINS='["http://localhost:5180"]' \
  venv/Scripts/python -m uvicorn app.main:app --port 8010
# production build pointed at it, served, audited
cd ../frontend
VITE_API_BASE_URL=http://localhost:8010 VITE_WS_BASE_URL=ws://localhost:8010 npx vite build --outDir dist-lh
npx vite preview --outDir dist-lh --port 5180 --strictPort
node scripts/lighthouse-audit.mjs
# live map with a running simulated fleet (stress backend on :8020, build on :5181)
node scripts/map-perf.mjs --base http://localhost:5181 --seconds 60 --out ../documents/sprint10/performance/map_perf_16_drones.json
```
