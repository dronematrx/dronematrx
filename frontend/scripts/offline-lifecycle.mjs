// Sprint 10.4 — offline lifecycle of the production build (service worker + IndexedDB).
//
// The script serves the build itself (`vite preview`) and *stops that server* for the
// offline phase, so an "offline" reload cannot quietly come from the network. The page
// is also put offline (context.setOffline) for API calls, and the script probes whether
// the service worker's own fetches can still reach the internet.
//
//   backend on :8010 (seeded e2e DB, CORS http://localhost:5180)
//   VITE_API_BASE_URL=http://localhost:8010 VITE_WS_BASE_URL=ws://localhost:8010 npx vite build --outDir dist-lh
//   node scripts/offline-lifecycle.mjs --dist dist-lh --out ../documents/sprint10/offline
import fs from 'node:fs'
import path from 'node:path'
import { spawn } from 'node:child_process'
import { chromium } from '@playwright/test'

const args = process.argv.slice(2)
const opt = (name, dflt) => {
  const i = args.indexOf(`--${name}`)
  return i >= 0 ? args[i + 1] : dflt
}
const DIST = opt('dist', 'dist-lh')
const PORT = Number(opt('port', '5180'))
const API = opt('api', 'http://localhost:8010')
const OUT = path.resolve(opt('out', '../documents/sprint10/offline'))
const BASE = `http://localhost:${PORT}`
const EMAIL = 'operator@dronematrx.com'
const PASSWORD = process.env.SEED_PASSWORD ?? 'DroneMatrx@2026'
fs.mkdirSync(path.join(OUT, 'screenshots'), { recursive: true })

const steps = []
function record(name, pass, detail = {}) {
  steps.push({ step: name, pass, ...detail })
  console.log(`${pass ? 'PASS' : 'FAIL'}  ${name}  ${JSON.stringify(detail)}`)
}
const shot = (page, name) => page.screenshot({ path: path.join(OUT, 'screenshots', `${name}.png`), fullPage: false })

let server = null
async function startServer() {
  server = spawn(process.platform === 'win32' ? 'npx.cmd' : 'npx', ['vite', 'preview', '--outDir', DIST, '--port', String(PORT), '--strictPort'],
    { stdio: 'ignore', shell: process.platform === 'win32' })
  for (let i = 0; i < 60; i++) {
    try {
      if ((await fetch(BASE)).ok) return
    } catch { /* not yet */ }
    await new Promise((r) => setTimeout(r, 500))
  }
  throw new Error('preview server did not start')
}
async function stopServer() {
  if (!server) return
  if (process.platform === 'win32') spawn('taskkill', ['/PID', String(server.pid), '/T', '/F'], { stdio: 'ignore' })
  else server.kill('SIGTERM')
  server = null
  for (let i = 0; i < 40; i++) {
    try {
      await fetch(BASE)
    } catch {
      return
    }
    await new Promise((r) => setTimeout(r, 250))
  }
  throw new Error('preview server did not stop')
}

const idbCounts = (page) => page.evaluate(async () => {
  const req = indexedDB.open('dronematrx-offline')
  const db = await new Promise((res, rej) => { req.onsuccess = () => res(req.result); req.onerror = () => rej(req.error) })
  const all = (s) => new Promise((res) => { const r = db.transaction(s).objectStore(s).getAllKeys(); r.onsuccess = () => res(r.result) })
  const out = { kv: await all('kv'), ops: (await all('ops')).length }
  db.close()
  return out
})
const cacheAudit = (page) => page.evaluate(async () => {
  const out = {}
  for (const name of await caches.keys()) out[name] = (await (await caches.open(name)).keys()).map((r) => r.url)
  return out
})

await startServer()
const browser = await chromium.launch({ headless: true })
const context = await browser.newContext({ viewport: { width: 1440, height: 900 } })
const page = await context.newPage()
const t0 = Date.now()
try {
  // ---------------------------------------------------------------- online
  await page.goto(BASE + '/login')
  await page.getByLabel('Email').fill(EMAIL)
  await page.getByLabel('Password').fill(PASSWORD)
  await page.getByRole('button', { name: 'Sign In' }).click()
  await page.waitForURL(/\/fleet/)
  await page.waitForFunction(() => !!navigator.serviceWorker?.controller, null, { timeout: 20_000 })
  record('service worker installed and controlling the page', true)

  await page.goto(BASE + '/map')
  await page.waitForFunction(() => document.querySelectorAll('img.leaflet-tile-loaded').length >= 4, null, { timeout: 30_000 })
  await page.waitForTimeout(2500)
  const tilesOnline = await page.evaluate(() => document.querySelectorAll('img.leaflet-tile-loaded').length)
  let caches1 = await cacheAudit(page)
  const tileEntries = (caches1['dm-tiles-v1'] ?? []).length
  record('viewed map tiles cached', tileEntries > 0, { tiles_on_screen: tilesOnline, tiles_cached: tileEntries })

  await page.goto(BASE + '/missions')
  await page.waitForTimeout(4000) // AppShell snapshots missions into IndexedDB
  const idb1 = await idbCounts(page)
  record('mission snapshot and user profile stored in IndexedDB', idb1.kv.includes('snapshot') && idb1.kv.includes('user'), { kv_keys: idb1.kv })

  caches1 = await cacheAudit(page)
  const allUrls = Object.values(caches1).flat()
  const apiCached = allUrls.filter((u) => u.startsWith(API) || u.includes('/api/'))
  record('no API response in any Cache Storage cache', apiCached.length === 0, { caches: Object.fromEntries(Object.entries(caches1).map(([k, v]) => [k, v.length])), api_entries: apiCached.length })
  await shot(page, '01_online_missions')

  // --------------------------------------------------------------- offline
  await context.setOffline(true)
  await stopServer()
  const probe = await page.evaluate(async () => {
    try {
      const r = await fetch(`https://a.tile.openstreetmap.org/1/0/0.png?probe=${Date.now()}`)
      return r.status
    } catch (e) {
      return String(e)
    }
  })
  record('uncached tile request while offline gets no network (cached tiles must come from the device)', probe !== 200, { uncached_tile_result: probe })

  await page.reload()
  await page.getByTestId('offline-badge').waitFor({ timeout: 15_000 })
  record('app shell reloads with the web server stopped', true)
  await page.getByTestId('offline-mission-list').waitFor({ timeout: 15_000 })
  const rows = await page.getByTestId('offline-mission-row').count()
  record('missions listed from the IndexedDB snapshot', rows > 0, { rows })
  await shot(page, '02_offline_missions_from_snapshot')

  await page.goto(BASE + '/map').catch(() => undefined) // navigation served by the SW
  await page.waitForTimeout(4000)
  const tilesOffline = await page.evaluate(() => document.querySelectorAll('img.leaflet-tile-loaded').length)
  record('map opens offline with cached tiles', tilesOffline > 0, { tiles_on_screen: tilesOffline })
  await shot(page, '03_offline_map_cached_tiles')

  await page.goto(BASE + '/missions').catch(() => undefined)
  await page.getByTestId('offline-mission-row').first().click()
  const text = `Offline lifecycle note ${Date.now()}`
  await page.getByTestId('offline-note').fill(text)
  await page.getByTestId('offline-note-add').click()
  await page.getByTestId('offline-queue-count').filter({ hasText: '1 queued' }).waitFor({ timeout: 10_000 })
  const idbOff = await idbCounts(page)
  record('note queued in IndexedDB while offline', idbOff.ops === 1, { ops: idbOff.ops })
  await shot(page, '04_offline_note_queued')

  // ------------------------------------------------------------ reconnect
  await startServer()
  await context.setOffline(false)
  const tSync = Date.now()
  await page.getByTestId('offline-queue-count').filter({ hasText: '0 queued' }).waitFor({ timeout: 30_000 })
  record('queue flushed automatically on reconnect', true, { sync_ms: Date.now() - tSync })
  const token = await page.evaluate(() => localStorage.getItem('dronematrx.access_token'))
  const events = await (await fetch(`${API}/safety/events?limit=50`, { headers: { Authorization: `Bearer ${token}` } })).json()
  const note = events.find((e) => e.kind === 'operator_note' && e.message === text)
  record('queued note stored on the server, flagged offline', !!note && note.details?.offline === true, { found: !!note })
  await shot(page, '05_reconnected_synced')

  // ------------------------------------------------------- security: logout
  await page.getByRole('button', { name: 'Log out' }).click()
  await page.waitForURL(/\/login|\/$/)
  await page.waitForTimeout(1000)
  const idbAfter = await idbCounts(page)
  const cachesAfter = await cacheAudit(page)
  const tokenAfter = await page.evaluate(() => localStorage.getItem('dronematrx.access_token'))
  record('logout wipes IndexedDB, data caches and the token', idbAfter.kv.length === 0 && idbAfter.ops === 0 && !tokenAfter &&
    !Object.keys(cachesAfter).some((k) => k.startsWith('dm-data-')), { kv: idbAfter.kv.length, ops: idbAfter.ops, caches: Object.keys(cachesAfter) })
  const oldTokenStatus = (await fetch(`${API}/auth/me`, { headers: { Authorization: `Bearer ${token}` } })).status
  record('old token refused by the server after logout', oldTokenStatus === 401, { status: oldTokenStatus })

  await context.setOffline(true)
  await page.goto(BASE + '/missions').catch(() => undefined)
  await page.waitForTimeout(3000)
  const url = page.url()
  const leaked = await page.getByTestId('offline-mission-row').count()
  record('after logout, offline start shows no mission data', leaked === 0 && !/\/missions/.test(new URL(url).pathname), { url, rows: leaked })
  await shot(page, '06_offline_after_logout')
} catch (err) {
  record('script error', false, { error: String(err).slice(0, 500) })
  await shot(page, 'error').catch(() => undefined)
} finally {
  await browser.close()
  await stopServer().catch(() => undefined)
}

const summary = { run_at: new Date().toISOString(), duration_s: Math.round((Date.now() - t0) / 1000), build: DIST, browser: 'Chromium (Playwright), headless',
  passed: steps.filter((s) => s.pass).length, failed: steps.filter((s) => !s.pass).length, steps }
fs.writeFileSync(path.join(OUT, 'offline_lifecycle_results.json'), JSON.stringify(summary, null, 2))
console.log(`${summary.passed} passed, ${summary.failed} failed`)
process.exit(summary.failed ? 1 : 0)
