/**
 * Showcase scenes. Each test opens straight on its scene (tokens injected, no
 * login on camera) and saves its video as documents/showcase/raw/<scene>.webm.
 * SHOWCASE_SCENES=a,b limits the run. Live scenes need a running SITL bench.
 */
import fs from 'node:fs'
import path from 'node:path'
import { expect, test, type Page } from '@playwright/test'
import { API, PASSWORD } from './helpers'

const RAW = path.resolve(process.cwd(), '..', 'documents', 'showcase', 'raw')
const REPLAY_MISSION = '569bb128-d537-496a-b5f6-60d2404f4700'
const PLAN_MISSION = process.env.PLAN_MISSION_ID ?? 'f463dc90-0551-4e4e-b9f5-60fd975ef891'
const only = (process.env.SHOWCASE_SCENES ?? '').split(',').filter(Boolean)

let tokens: { access_token: string; refresh_token: string }

test.beforeAll(async () => {
  const r = await fetch(`${API}/auth/login`, { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ email: 'admin@dronematrx.com', password: PASSWORD }) })
  tokens = await r.json()
  fs.mkdirSync(RAW, { recursive: true })
})

test.beforeEach(async ({ page }) => {
  await page.addInitScript(([a, b]) => {
    localStorage.setItem('dronematrx.access_token', a)
    localStorage.setItem('dronematrx.refresh_token', b)
  }, [tokens.access_token, tokens.refresh_token])
})

/** Mark where the usable footage starts (seconds into the video). */
const marks: Record<string, number> = {}
let t0 = 0
async function begin(page: Page, url: string, ready: () => Promise<void>) {
  t0 = Date.now()
  await page.goto(url)
  await ready()
  await page.waitForTimeout(800)
  return (Date.now() - t0) / 1000
}

async function save(page: Page, scene: string, start: number) {
  const end = (Date.now() - t0) / 1000
  const v = page.video()
  await page.close()
  if (v) await v.saveAs(path.join(RAW, `${scene}.webm`))
  marks[scene] = start
  const f = path.join(RAW, 'marks.json')
  const all = fs.existsSync(f) ? JSON.parse(fs.readFileSync(f, 'utf8')) : {}
  all[scene] = { start, end, t0_epoch: t0 / 1000 }
  fs.writeFileSync(f, JSON.stringify(all, null, 2))
}

function scene(name: string, fn: (page: Page) => Promise<void>) {
  test(name, async ({ page }) => {
    test.skip(only.length > 0 && !only.includes(name), 'not selected')
    await fn(page)
  })
}

async function glide(page: Page, dx: number, dy: number, steps = 40) {
  const map = page.locator('.leaflet-container').first()
  const b = await map.boundingBox()
  if (!b) return
  const x = b.x + b.width / 2, y = b.y + b.height / 2
  await page.mouse.move(x, y)
  await page.mouse.down()
  await page.mouse.move(x + dx, y + dy, { steps })
  await page.mouse.up()
}

scene('fleet', async (page) => {
  const s = await begin(page, '/fleet', async () => { await page.waitForLoadState('networkidle') })
  await page.waitForTimeout(3000)
  await page.mouse.wheel(0, 400)
  await page.waitForTimeout(2500)
  await save(page, 'fleet', s)
})

scene('plan', async (page) => {
  const s = await begin(page, `/missions/${PLAN_MISSION}/plan`, async () => { await page.waitForLoadState('networkidle') })
  await page.waitForTimeout(2500)
  await glide(page, -120, 40)
  await page.waitForTimeout(3000)
  await save(page, 'plan', s)
})

scene('geofences', async (page) => {
  const s = await begin(page, '/settings?tab=geofences', async () => { await page.waitForLoadState('networkidle') })
  await page.waitForTimeout(2500)
  await glide(page, 150, -60)
  await page.waitForTimeout(2500)
  await save(page, 'geofences', s)
})

scene('replay', async (page) => {
  const s = await begin(page, `/missions/${REPLAY_MISSION}/replay`, async () => { await expect(page.getByTestId('scrubber')).toBeVisible() })
  await page.getByTestId('speed').selectOption('16')
  await page.getByTestId('play-pause').click()
  await page.waitForTimeout(13_000)
  await page.getByTestId('play-pause').click()
  await page.waitForTimeout(800)
  await save(page, 'replay', s)
})

scene('report', async (page) => {
  const s = await begin(page, `/missions/${REPLAY_MISSION}/replay`, async () => { await expect(page.getByTestId('scrubber')).toBeVisible() })
  await page.getByRole('tab', { name: /report/i }).click()
  await page.waitForTimeout(1200)
  await page.getByTestId('generate-report').click()
  await expect(page.getByTestId('report-row').first()).toContainText(/completed/i, { timeout: 120_000 })
  await page.waitForTimeout(2500)
  await save(page, 'report', s)
})

scene('models', async (page) => {
  const s = await begin(page, '/settings?tab=models', async () => { await expect(page.getByTestId('model-card').first()).toBeVisible() })
  await page.waitForTimeout(4000)
  await save(page, 'models', s)
})

scene('recovery', async (page) => {
  const s = await begin(page, '/settings?tab=recovery', async () => { await expect(page.getByTestId('recovery-policy')).toBeVisible() })
  await page.waitForTimeout(2500)
  await glide(page, -100, 30)
  await page.waitForTimeout(2500)
  await save(page, 'recovery', s)
})

/** Live: needs a flying SITL bench. Records LIVE_SECONDS of mission control. */
scene('mission-control-live', async (page) => {
  const s = await begin(page, '/mission-control', async () => { await page.waitForLoadState('networkidle') })
  if (process.env.LIVE_SELECT) await page.getByText(process.env.LIVE_SELECT, { exact: true }).first().click().catch(() => undefined)
  if (process.env.LIVE_LAYOUT) await page.getByTestId('mc-layout-' + process.env.LIVE_LAYOUT).click().catch(() => undefined)
  if (process.env.LIVE_CENTER) {
    const [la, ln, z] = process.env.LIVE_CENTER.split(',').map(Number)
    await page.evaluate(([a, b, c]) => (window as unknown as { __dmMap: { setView: (p: [number, number], z: number) => void } }).__dmMap.setView([a, b], c) && undefined, [la, ln, z])
  }
  fs.writeFileSync(path.join(RAW, 'live_started.json'), JSON.stringify({ t0_epoch: t0 / 1000, ready_s: s }))
  await page.waitForTimeout(Number(process.env.LIVE_SECONDS ?? 40) * 1000)
  await save(page, 'mission-control-live', s)
})
