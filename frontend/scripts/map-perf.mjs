// Sprint 10.3 — live map performance with a running simulated fleet.
//
// Opens the signed-in map page of a production build while drones are streaming, and
// for --seconds measures: animation frames per second (requestAnimationFrame), long
// tasks (> 50 ms), WebSocket frames and telemetry samples per second, the drones drawn
// on the map, and the JS heap at the start and end.
//
//   node scripts/map-perf.mjs --base http://localhost:5181 --api http://localhost:8020 --seconds 60 --out file.json
import fs from 'node:fs'
import { chromium } from '@playwright/test'

const args = process.argv.slice(2)
const opt = (name, dflt) => {
  const i = args.indexOf(`--${name}`)
  return i >= 0 ? args[i + 1] : dflt
}
const BASE = opt('base', 'http://localhost:5181')
const SECONDS = Number(opt('seconds', '60'))
const OUT = opt('out', '')
const ROUTE = opt('route', '/map')
const EMAIL = opt('email', 'operator@dronematrx.com')
const PASSWORD = process.env.SEED_PASSWORD ?? 'DroneMatrx@2026'

const browser = await chromium.launch({ headless: true, args: ['--enable-precise-memory-info'] })
const page = await browser.newPage({ viewport: { width: 1600, height: 1000 } })

const ws = { frames: 0, batches: 0, samples: 0, bytes: 0, types: {} }
let counting = false
page.on('websocket', (socket) => {
  socket.on('framereceived', ({ payload }) => {
    if (!counting || typeof payload !== 'string') return
    ws.frames += 1
    ws.bytes += payload.length
    try {
      const m = JSON.parse(payload)
      ws.types[m.type] = (ws.types[m.type] ?? 0) + 1
      if (m.type === 'telemetry_batch') {
        ws.batches += 1
        ws.samples += Array.isArray(m.data) ? m.data.length : 0
      } else if (m.type === 'telemetry') ws.samples += 1
    } catch {
      /* non-JSON frame */
    }
  })
})

await page.goto(BASE + '/login')
await page.getByLabel('Email').fill(EMAIL)
await page.getByLabel('Password').fill(PASSWORD)
await page.getByRole('button', { name: 'Sign In' }).click()
await page.waitForURL(/\/fleet/)
await page.goto(BASE + ROUTE)
await page.waitForTimeout(5000) // tiles, first telemetry

await page.evaluate(() => {
  const w = window
  w.__perf = { frames: 0, longTasks: [], heapStart: performance.memory?.usedJSHeapSize ?? null }
  const tick = () => {
    w.__perf.frames += 1
    w.__perf.raf = requestAnimationFrame(tick)
  }
  w.__perf.raf = requestAnimationFrame(tick)
  new PerformanceObserver((list) => {
    for (const e of list.getEntries()) w.__perf.longTasks.push(Math.round(e.duration))
  }).observe({ type: 'longtask', buffered: false })
})
counting = true
const t0 = Date.now()
await page.waitForTimeout(SECONDS * 1000)
counting = false
const elapsed = (Date.now() - t0) / 1000

const client = await page.evaluate(() => {
  const w = window
  cancelAnimationFrame(w.__perf.raf)
  return {
    frames: w.__perf.frames,
    longTasks: w.__perf.longTasks,
    heapStart: w.__perf.heapStart,
    heapEnd: performance.memory?.usedJSHeapSize ?? null,
    markers: document.querySelectorAll('.leaflet-marker-icon').length,
    paths: document.querySelectorAll('.leaflet-overlay-pane path').length,
  }
})
await browser.close()

const lt = client.longTasks
const result = {
  route: ROUTE,
  measured_s: Math.round(elapsed * 10) / 10,
  headless: true,
  fps: Math.round((client.frames / elapsed) * 10) / 10,
  long_tasks: { count: lt.length, max_ms: lt.length ? Math.max(...lt) : 0, total_ms: lt.reduce((a, b) => a + b, 0) },
  websocket: {
    frames_per_s: Math.round((ws.frames / elapsed) * 10) / 10,
    telemetry_batches_per_s: Math.round((ws.batches / elapsed) * 10) / 10,
    telemetry_samples_per_s: Math.round((ws.samples / elapsed) * 10) / 10,
    samples_per_batch: ws.batches ? Math.round((ws.samples / ws.batches) * 10) / 10 : null,
    kb_per_s: Math.round((ws.bytes / 1024 / elapsed) * 10) / 10,
    frame_types: ws.types,
  },
  map: { marker_icons: client.markers, vector_paths: client.paths },
  js_heap_mb: {
    start: client.heapStart ? Math.round(client.heapStart / 1048576 * 10) / 10 : null,
    end: client.heapEnd ? Math.round(client.heapEnd / 1048576 * 10) / 10 : null,
  },
}
console.log(JSON.stringify(result, null, 2))
if (OUT) fs.writeFileSync(OUT, JSON.stringify(result, null, 2))
