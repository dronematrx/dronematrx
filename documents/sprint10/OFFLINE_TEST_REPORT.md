# Drone MatrX: Offline Mode Test Report (Sprint 10.4)

Date: 2026-12-16 (re-run after the logout fix below; first run 2026-12-15) · Branch `sprint-9-10` · Status: **TESTED** (browser, simulated network loss on one laptop)

## 1. What offline mode does

| Feature | How | Status |
|---|---|---|
| App opens without a network | Service worker (`frontend/public/sw.js`): navigations are network-first, falling back to the cached `index.html`; hashed `/assets/*` are cache-first. It registers only in production builds. | TESTED |
| Map tiles | Tiles the user has **viewed** are cached (`dm-tiles-v1`), bounded (default 3,000, set by the Map tiles plugin) with oldest-first eviction. There is no bulk prefetch, which the OpenStreetMap tile policy forbids (decision recorded in the implementation plan). | TESTED |
| Local data | IndexedDB `dronematrx-offline`: the last signed-in user profile and a mission snapshot (`kv`), and queued operations (`ops`) | TESTED |
| Work while offline | Field notes on a mission, and mission renames, are queued with a client operation id, their time and their owner | TESTED |
| Store-and-forward sync | On reconnect the queue is sent to `POST /offline/sync` automatically (or with *Sync now*) | TESTED |
| Idempotency and conflicts | The server stores each client operation id and its result. Replays return the stored result and never apply twice. An edit of a mission that changed on the server meanwhile becomes a **conflict** (*Keep mine* / *Keep server version*), never a silent overwrite. | TESTED (backend tests) |
| Offline security | API responses are never cached; logout wipes IndexedDB and data caches; an offline start after logout shows no data | TESTED |

## 2. The lifecycle test

Script: `frontend/scripts/offline-lifecycle.mjs`, run on 2026-12-16 against a **production build** (`vite build`, service worker active) with Chromium (Playwright, headless). Result: **14 passed, 0 failed** (also 14/14 on 2026-12-15). Raw results: `offline/offline_lifecycle_results.json`.

**How "offline" was made real.** Playwright's offline switch (`context.setOffline`) blocks the page's own requests. It is not certain that it also covers the service worker's fetches. If it didn't, an "offline" reload could quietly come from the live server and pass. So the script serves the build itself and **stops that web server** for the offline phase. The page is also set offline, which cuts off the API, and the script probes an uncached tile URL: it failed (`TypeError: Failed to fetch`), so no network was reachable. The shell, the missions and the map tiles seen offline therefore came from the device.

| # | Step | Result | Measured |
|---|---|---|---|
| 1 | Service worker installed and controlling the page | PASS | |
| 2 | Viewed map tiles cached | PASS | 20 tiles on screen, 20 cached |
| 3 | Mission snapshot and user profile stored in IndexedDB | PASS | keys `snapshot`, `user` |
| 4 | No API response in any Cache Storage cache | PASS | caches: shell 33 entries, tiles 20; **API entries 0** |
| 5 | Uncached tile request while offline gets no network | PASS | `Failed to fetch` |
| 6 | App shell reloads with the web server **stopped** | PASS | OFFLINE badge shown |
| 7 | Missions listed from the IndexedDB snapshot | PASS | 38 rows, marked "saved on this device … read only until you reconnect" |
| 8 | Map opens offline with cached tiles | PASS | 20 tiles drawn |
| 9 | Note queued in IndexedDB while offline | PASS | 1 operation |
| 10 | Queue flushed automatically on reconnect | PASS | **89 ms** from reconnect to an empty queue (198 ms on 2026-12-15) |
| 11 | Queued note stored on the server, flagged offline | PASS | `operator_note`, `details.offline = true` |
| 12 | Logout wipes IndexedDB, data caches and the token | PASS | kv 0, ops 0; remaining caches: shell, tiles |
| 13 | Old token refused by the server after logout | PASS | HTTP 401 |
| 14 | After logout, an offline start shows no mission data | PASS | redirected to `/login`, 0 rows |

### Screenshots (`offline/screenshots/`)
| File | Shows |
|---|---|
| `01_online_missions.png` | missions page online |
| `02_offline_missions_from_snapshot.png` | web server stopped: OFFLINE badge, missions from the device snapshot (read only) |
| `03_offline_map_cached_tiles.png` | map drawn from cached tiles with no network |
| `04_offline_note_queued.png` | a field note queued ("1 queued") |
| `05_reconnected_synced.png` | back online: queue empty |
| `06_offline_after_logout.png` | after logout, offline: login page only |

### Defect found on 2026-12-16: data written after logout

The E2E logout test failed once: one `kv` record was still in IndexedDB right after
logout. `logout()` starts the wipe without waiting, so a write still in flight from the
signed-in session (the profile or mission snapshot) could land **after** the wipe and leave
the previous user's data on the device. Fix (`frontend/src/offline/db.ts`): every `kv`
write checks for a signed-in token at the moment its IndexedDB transaction is created.
Logout clears the token before the database, so an in-flight write is either removed by
the wipe or skipped. The E2E test now waits for the wipe to settle and checks again a
second later that the stores are still empty; the full suite and this lifecycle script
passed afterwards.

## 3. Other tests that cover offline mode

| Test | Checks |
|---|---|
| E2E `offline: note queued while offline is synced on reconnect and stored as a mission event` (CI suite, dev build) | queue → reconnect → note stored as a mission event with `source operator`, `offline true` |
| E2E `logout revokes the session and wipes offline data` | IndexedDB counts settle at 0 after logout and stay 0; the old token is refused; another signed-in browser of the same user is sent to the login page |
| `test_offline_sync_is_idempotent_and_notes_reach_replay_and_analytics` | the same operation id sent twice is applied once; the note reaches replay and analytics |
| `test_offline_edit_conflicts_instead_of_overwriting` | a rename against a mission changed on the server returns `conflict` with both versions |
| `test_offline_sync_reauthorises_and_isolates` | each operation is re-authorised on sync; another user's operation id cannot be replayed; another organization's mission is rejected |
| Vitest `store-and-forward sync queue` (3 tests) | sends queued ops in order on flush, removes applied ones and keeps conflicts; a network failure keeps ops pending for retry; never sends another user's queued ops |

## 4. Limitations

- **Tested on one laptop with a simulated network loss**, not in the field (no flaky radio, no captive portal, no long multi-hour outage).
- **Unsynced operations are discarded on logout** (security over durability). Sync before logging out; the badge shows "N queued".
- Only **field notes and mission renames** work offline. Planning, flying and geofence edits need the server: they depend on CBBA, validation and live aircraft.
- Only **viewed** tiles are available offline. Area prefetch exists only for a tile server the operator owns or licenses (Map tiles plugin), and it was not tested here.
- The mission snapshot is read-only and as fresh as the last online visit; the page shows its time.
- The service worker is not active in the Vite dev server or the E2E dev build (on purpose, so stale caches never hide code changes), so the CI E2E suite tests the queue and sync but not the service worker. The service worker is covered by this lifecycle script.

## 5. How to run it

```bash
# backend on :8010 against the seeded e2e database, CORS for :5180
cd backend
DATABASE_URL=postgresql+psycopg2://dronematrx:dronematrx@localhost:5433/dronematrx_e2e python scripts/seed_e2e.py
DATABASE_URL=... CORS_ORIGINS='["http://localhost:5180"]' NATS_CONSUMER_TAG=e2e python -m uvicorn app.main:app --port 8010
# production build pointed at it, then the script (it serves the build itself)
cd ../frontend
VITE_API_BASE_URL=http://localhost:8010 VITE_WS_BASE_URL=ws://localhost:8010 npx vite build --outDir dist-lh
node scripts/offline-lifecycle.mjs --dist dist-lh --out ../documents/sprint10/offline
```
