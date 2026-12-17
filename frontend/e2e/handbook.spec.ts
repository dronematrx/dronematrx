import fs from 'node:fs'
import path from 'node:path'
import { expect, test, type Locator, type Page } from '@playwright/test'

/**
 * Takes every screenshot of the operator handbook from the running application.
 * The numbered badges are drawn over the real page; the numbers are explained in the
 * handbook text (docs-site/docs/handbook). Nothing on the page is mocked.
 */
const PASSWORD = process.env.SEED_PASSWORD ?? 'DroneMatrx@2026'
const API = process.env.E2E_API ?? 'http://localhost:8010'
const ROOT = path.resolve(process.cwd(), '..')
const SITE = path.join(ROOT, 'docs-site', 'static', 'img', 'handbook')
const SPRINT = path.join(ROOT, 'documents', 'sprint11')
const AREA = { lat: 23.2051, lng: 72.6329, half: 0.002 } // open ground, clear of every seeded zone

type Mark = Locator | [Locator, 'left' | 'right']

/** Screenshot with numbered badges 1..n on the given elements. */
async function shot(page: Page, name: string, marks: Mark[] = []) {
  await page.waitForTimeout(700) // map tiles and transitions
  for (let i = 0; i < 8 && (await page.getByTestId('toast').count()); i++) await page.getByTestId('toast').first().getByRole('button').first().click({ timeout: 2000 }).catch(() => undefined) // close notifications, as an operator would
  for (const [i, m] of marks.entries()) {
    const [loc, side] = Array.isArray(m) ? m : [m, 'left' as const]
    const off = await loc.first().evaluate((el, [n, right]) => {
      const r = el.getBoundingClientRect()
      if (r.width === 0 || r.top < 0 || r.top > innerHeight - 20 || r.left > innerWidth - 20) return true
      const box = document.createElement('div')
      box.className = 'hb-mark'
      box.style.cssText = `position:fixed;z-index:99999;pointer-events:none;left:${r.left - 3}px;top:${r.top - 3}px;width:${r.width + 2}px;height:${r.height + 2}px;border:2px solid #ffb020;border-radius:6px`
      const b = document.createElement('div')
      b.textContent = String(n)
      const x = right ? Math.min(innerWidth - 26, r.right - 10) : Math.max(2, r.left - 15)
      b.className = 'hb-mark'
      b.style.cssText = `position:fixed;z-index:100000;pointer-events:none;left:${x}px;top:${Math.max(2, r.top - 14)}px;width:24px;height:24px;border-radius:50%;background:#ffb020;color:#111;font:700 14px/24px system-ui;text-align:center;box-shadow:0 0 0 2px #111`
      document.body.append(box, b)
      return false
    }, [i + 1, side === 'right'] as [number, boolean], { timeout: 5000 }).catch(() => true)
    if (off) console.log(`WARNING ${name}: mark ${i + 1} is not visible`)
  }
  fs.mkdirSync(SITE, { recursive: true })
  await page.screenshot({ path: path.join(SITE, `${name}.png`) })
  await page.evaluate(() => document.querySelectorAll('.hb-mark').forEach((e) => e.remove()))
}

async function login(page: Page, email = 'operator@dronematrx.com') {
  await page.goto('/login')
  await page.getByLabel('Email').fill(email)
  await page.getByLabel('Password').fill(PASSWORD)
  await page.getByRole('button', { name: 'Sign In' }).click()
  await expect(page).toHaveURL(/\/fleet/)
}

async function clickMap(page: Page, testId: string, lat: number, lng: number) {
  const box = (await page.locator(`[data-testid="${testId}"] .leaflet-container`).boundingBox())!
  const pt = await page.evaluate(([la, ln]) => (window as unknown as { __dmMap: { latLngToContainerPoint: (p: number[]) => { x: number; y: number } } }).__dmMap.latLngToContainerPoint([la, ln]), [lat, lng])
  await page.mouse.click(box.x + pt.x, box.y + pt.y)
}

async function keep(page: Page, name: string) {
  const v = page.video()
  await page.close()
  fs.mkdirSync(path.join(SPRINT, 'recordings'), { recursive: true })
  await v?.saveAs(path.join(SPRINT, 'recordings', `${name}.webm`)) // local only, see .gitignore
}

test.describe.configure({ mode: 'serial' })
let missionId = ''

test.beforeAll(async ({ request }) => {
  // The seed only has small flight areas; a real organization draws one around the place it works in.
  const login = await request.post(`${API}/auth/login`, { data: { email: 'admin@dronematrx.com', password: PASSWORD } })
  const headers = { Authorization: `Bearer ${(await login.json()).access_token}` }
  const have = (await (await request.get(`${API}/geofences`, { headers })).json()) as { name: string }[]
  if (have.some((g) => g.name === 'City operations area')) return
  const [w, s, e, n] = [72.55, 23.15, 72.75, 23.3]
  const r = await request.post(`${API}/geofences`, { headers, data: { name: 'City operations area', type: 'inclusion', geometry: { type: 'Polygon', coordinates: [[[w, s], [e, s], [e, n], [w, n], [w, s]]] } } })
  expect(r.ok(), await r.text()).toBeTruthy()
})

test('introduction: sign in, fleet, navigation', async ({ page }) => {
  await page.goto('/login')
  await page.getByLabel('Email').fill('operator@dronematrx.com')
  await shot(page, '01-login', [page.getByLabel('Email'), page.getByLabel('Password'), page.getByRole('button', { name: 'Sign In' })])
  await login(page)
  await page.waitForLoadState('networkidle')
  await page.waitForTimeout(3000)
  await shot(page, '02-fleet-overview', [page.getByLabel('Open navigation'), page.getByRole('navigation', { name: 'Page actions' })])
  await page.getByLabel('Open navigation').click()
  await shot(page, '03-navigation', [page.getByRole('navigation', { name: 'Primary navigation' })])
  await keep(page, '01_sign_in_and_fleet')
})

test('mission planning: list, wizard, no-fly zone', async ({ page }) => {
  await login(page)
  await page.goto('/missions')
  await expect(page.getByTestId('mission-row').first()).toBeVisible()
  await page.getByTestId('new-mission-name').fill('River bank survey')
  await shot(page, '04-missions', [page.getByTestId('new-mission-name'), page.getByTestId('create-mission'), page.getByTestId('create-simulation'), page.locator('.dm-mission-table')])
  await page.getByTestId('create-mission').click()
  await expect(page.getByTestId('wizard-step-1')).toBeVisible()
  await page.getByTestId('template-survey').click()
  await shot(page, '05-wizard-template', [page.getByTestId('template-survey')])
  await page.getByTestId('wizard-next-1').click()
  await page.getByTestId('draw-rectangle').click()
  await clickMap(page, 'wizard-map', AREA.lat - AREA.half, AREA.lng - AREA.half)
  await clickMap(page, 'wizard-map', AREA.lat + AREA.half, AREA.lng + AREA.half)
  await expect(page.getByTestId('aoi-vertex-count')).toContainText('4')
  await page.waitForTimeout(1500)
  await shot(page, '06-wizard-area', [page.getByTestId('draw-rectangle'), page.getByTestId('aoi-vertex-count'), page.getByTestId('wizard-next-2')])
  await page.getByTestId('wizard-next-2').click()
  await page.getByTestId('flight-altitude').fill('60')
  await page.getByTestId('flight-speed').fill('10')
  await shot(page, '07-wizard-flight', [page.getByTestId('flight-altitude'), page.getByTestId('flight-speed')])
  await page.getByTestId('wizard-next-3').click()
  await page.getByTestId('sensor-camera').waitFor()
  await shot(page, '08-wizard-drones', [page.getByTestId('sensor-camera')])
  await page.getByTestId('wizard-next-4').click()
  await page.getByTestId('constraint-min-battery').fill('35')
  await page.getByTestId('constraint-max-tasks').fill('25')
  await shot(page, '09-wizard-constraints', [page.getByTestId('constraint-min-battery'), page.getByTestId('constraint-max-tasks')])
  await page.getByTestId('wizard-next-5').click()
  await expect(page.getByTestId('validation-result')).toContainText('PASSED', { timeout: 30_000 })
  await page.waitForTimeout(1500)
  await shot(page, '10-wizard-review', [page.getByTestId('cbba-status'), page.getByTestId('lane-card').first(), page.getByTestId('validation-result')])
  await page.getByTestId('arm-mission').scrollIntoViewIfNeeded()
  await shot(page, '10b-wizard-arm', [page.getByTestId('arm-mission')])
  await page.goto('/missions')
  await page.getByTestId('mission-row').filter({ hasText: 'Airport Approach Survey' }).dblclick()
  await expect(page.getByTestId('wizard-step-6')).toBeVisible()
  await expect(page.getByTestId('nfz-conflict-banner')).toBeVisible()
  await page.waitForTimeout(1500)
  await shot(page, '11-no-fly-zone-conflict', [page.getByTestId('nfz-conflict-banner')])
  await keep(page, '02_mission_planning')
})

test('geofences and settings', async ({ page }) => {
  await login(page, 'admin@dronematrx.com')
  await page.goto('/settings?tab=geofences')
  await expect(page.getByTestId('geofence-list')).toContainText('NFZ')
  await page.getByTestId('geofence-name').fill('Water tower')
  await page.waitForTimeout(1500)
  await shot(page, '12-geofences', [page.getByTestId('geofence-name'), page.getByTestId('geofence-type'), page.getByTestId('geofence-draw-polygon'), page.getByTestId('geofence-save'), page.getByTestId('geofence-list')])
  await page.goto('/settings?tab=organization')
  await page.waitForLoadState('networkidle')
  await shot(page, '13-settings-organization', [page.getByRole('navigation', { name: 'Settings sections' })])
  await page.goto('/settings?tab=users')
  await expect(page.getByTestId('user-row').first()).toBeVisible()
  await shot(page, '14-settings-users', [page.getByTestId('user-invite-open'), page.getByTestId('user-create-open'), page.getByTestId('users-table')])
  await page.goto('/settings?tab=api-keys')
  if ((await page.getByTestId('key-row').count()) === 0) {
    await page.getByTestId('key-create-open').click()
    await page.getByTestId('key-name').fill('Control room display')
    await page.getByTestId('key-submit').click()
    await page.getByTestId('key-hide').click() // the key itself never appears in a screenshot
  }
  await page.getByTestId('key-create-open').click()
  await page.getByTestId('key-name').fill('Weather service')
  await expect(page.getByTestId('key-secret')).toHaveCount(0)
  await shot(page, '15-settings-api-keys', [page.getByTestId('key-create-open'), page.getByTestId('key-role'), page.getByTestId('key-submit'), page.getByTestId('keys-table')])
  await page.goto('/settings?tab=health')
  await page.waitForLoadState('networkidle')
  await page.waitForTimeout(2000)
  await shot(page, '16-settings-health')
  await page.goto('/settings?tab=recovery')
  await expect(page.getByTestId('recovery-policy')).toBeVisible()
  await page.waitForTimeout(1500)
  await shot(page, '17-settings-recovery', [page.getByTestId('recovery-policy')])
  await keep(page, '03_geofences_and_settings')
})

test('simulation, live operations', async ({ page, context }) => {
  await login(page)
  await page.goto('/missions')
  await page.getByTestId('new-mission-name').fill('Sector 21 survey (simulation)')
  await page.getByTestId('create-simulation').click()
  await expect(page).toHaveURL(/\/simulate/)
  missionId = page.url().split('/missions/')[1].split('/')[0]
  await page.getByTestId('sim-task-type').selectOption('survey')
  await page.waitForTimeout(1500)
  await page.getByTestId('sim-draw-rectangle').click()
  await clickMap(page, 'sim-map', 23.24 - 0.0009, 72.65 - 0.0009)
  await clickMap(page, 'sim-map', 23.24 + 0.0009, 72.65 + 0.0009)
  await page.getByTestId('sim-save-aoi').click()
  await page.waitForTimeout(1500)
  await page.getByTestId('sim-drone-count').selectOption('3')
  await page.getByTestId('sim-stage-drones').click()
  await expect(page.getByTestId('sim-drone-availability')).toContainText('3 selected')
  await shot(page, '18-simulation-setup', [page.getByTestId('sim-task-type'), page.getByTestId('sim-draw-rectangle'), page.getByTestId('sim-drone-count'), page.getByTestId('sim-stage-drones')])
  await page.getByTestId('sim-altitude').fill('30')
  await page.getByTestId('sim-speed-mps').fill('8')
  await page.getByTestId('sim-overlap').fill('40')
  await page.getByTestId('sim-generate-plan').click()
  await expect(page.getByTestId('sim-cbba-status')).toContainText('converged', { timeout: 30_000 })
  await page.getByTestId('sim-generate-world').click()
  await expect(page.getByTestId('sim-world-meta')).toBeVisible({ timeout: 120_000 })
  await page.getByTestId('sim-run-preflight').click()
  await expect(page.getByTestId('sim-start')).toBeEnabled({ timeout: 30_000 })
  await page.getByTestId('sim-start').scrollIntoViewIfNeeded()
  await shot(page, '19-simulation-ready', [page.getByTestId('sim-preflight'), page.getByTestId('sim-start')])
  await page.getByTestId('sim-start').click()
  await expect(page.getByTestId('sim-state')).toHaveText('RUNNING', { timeout: 8 * 60_000 })
  await expect(page.locator('path.dm-sim-track').first()).toBeAttached({ timeout: 180_000 })
  await page.waitForTimeout(25_000)
  await page.getByTestId('sim-controls').scrollIntoViewIfNeeded()
  await shot(page, '20-simulation-running', [page.getByTestId('sim-controls'), page.getByTestId('sim-pause'), page.getByTestId('sim-speed-1'), page.getByTestId('sim-stop'), [page.getByTestId('sim-drone-table'), 'right']])
  await page.getByTestId('sim-event-timeline').scrollIntoViewIfNeeded()
  await shot(page, '21-simulation-events', [page.getByTestId('sim-event-timeline')])

  // Live operations, while the same drones are flying.
  const mc = await context.newPage()
  await mc.goto('/mission-control')
  await expect(mc.getByTestId('mc-fleet-list')).toContainText('SIM-01', { timeout: 30_000 })
  await mc.getByTestId('mc-drone-SIM-01').click()
  await mc.waitForTimeout(5000)
  await shot(mc, '22-mission-control', [mc.getByTestId('mc-fleet-summary'), mc.getByTestId('mc-drone-SIM-01'), mc.getByTestId('mc-map'), mc.getByTestId('mc-hold-all'), mc.getByTestId('mc-ws-state'), [mc.getByTestId('mc-right'), 'right']])
  await mc.getByTestId('mc-fleet-search').fill('DMX-002') // short list: the commands are right below it
  await mc.getByTestId('mc-drone-DMX-002').click()
  await mc.getByTestId('mc-hold').click({ timeout: 10_000 })
  await expect(mc.getByTestId('mc-command-log')).toBeVisible()
  await mc.waitForTimeout(2500)
  await shot(mc, '23-drone-commands', [mc.getByTestId('mc-drone-control'), mc.getByTestId('mc-quick-actions'), mc.getByTestId('mc-command-log')])
  await mc.getByTestId('mc-resume').click({ timeout: 5000 }).catch(() => undefined)
  await mc.getByTestId('mc-fleet-search').fill('')
  await mc.getByTestId('mc-tab-detections').click()
  await shot(mc, '25-detections', [mc.getByTestId('mc-detection-feed')])
  await keep(mc, '05_mission_control')

  await page.bringToFront()
  await expect(page.getByTestId('sim-report')).toBeVisible({ timeout: 15 * 60_000 })
  await page.waitForTimeout(1500)
  await page.getByTestId('sim-report').scrollIntoViewIfNeeded()
  await shot(page, '26-simulation-report', [page.getByTestId('report-status'), page.getByTestId('report-tasks'), page.getByTestId('report-coverage')])
  await keep(page, '04_simulation')
})

test('command for all drones', async ({ page }) => {
  await login(page)
  await page.goto('/mission-control')
  await expect(page.getByTestId('mc-fleet-list')).toContainText('DMX-002', { timeout: 30_000 })
  await page.waitForTimeout(3000)
  await page.getByTestId('mc-hold-all').click()
  await expect(page.getByTestId('mc-fleet-targets')).toBeVisible()
  await shot(page, '24-fleet-command', [page.getByTestId('mc-fleet-targets'), page.getByTestId('mc-fleet-excluded')])
  await page.getByTestId('mc-fleet-confirm').scrollIntoViewIfNeeded()
  await shot(page, '24b-fleet-command-confirm', [page.getByTestId('mc-fleet-cancel'), page.getByTestId('mc-fleet-confirm')])
  await page.getByTestId('mc-fleet-cancel').click()
})

test('replay and reports', async ({ page, request }) => {
  await login(page)
  if (!missionId) {
    const t = (await (await request.post(`${API}/auth/login`, { data: { email: 'operator@dronematrx.com', password: PASSWORD } })).json()).access_token
    missionId = (await (await request.get(`${API}/api/v1/missions?execution_mode=simulation&status=completed`, { headers: { Authorization: `Bearer ${t}` } })).json()).data[0].id
  }
  await page.goto(`/missions/${missionId}/replay`)
  await expect(page.getByTestId('scrubber')).toBeVisible({ timeout: 30_000 })
  await page.getByTestId('speed').selectOption('8')
  await page.getByTestId('play-pause').click()
  await page.waitForTimeout(7000)
  await page.getByTestId('play-pause').click()
  await shot(page, '27-replay', [page.getByTestId('play-pause'), page.getByTestId('speed'), page.getByTestId('scrubber'), [page.getByTestId('event-list'), 'right'], page.getByTestId('data-source')])
  await page.getByTestId('event-list').locator('button').filter({ hasText: /completed/i }).first().click()
  await shot(page, '28-replay-event', [[page.getByTestId('event-list'), 'right'], page.getByTestId('replay-time')])
  await page.getByRole('tab', { name: /report/i }).click()
  await page.getByTestId('generate-report').scrollIntoViewIfNeeded()
  const before = await page.getByTestId('report-row').count()
  await page.getByTestId('generate-report').click()
  await expect(page.getByTestId('report-row')).toHaveCount(before + 1)
  await expect(page.getByTestId('report-row').first()).toContainText(/ready|completed|done/i, { timeout: 120_000 })
  await shot(page, '29-report-generated', [page.getByTestId('generate-report'), page.getByTestId('report-row').first()])
  await page.goto('/reports')
  await page.waitForLoadState('networkidle')
  await page.waitForTimeout(1000)
  await shot(page, '30-reports', [page.getByTestId('report-mission')])
  await page.goto('/analytics')
  await expect(page.getByTestId('kpi-tiles')).toBeVisible()
  await page.waitForTimeout(1500)
  await shot(page, '31-analytics', [page.getByTestId('kpi-tiles')])
  await keep(page, '06_replay_and_reports')
})

test.afterAll(() => {
  const dst = path.join(SPRINT, 'screenshots')
  fs.mkdirSync(dst, { recursive: true })
  for (const f of fs.readdirSync(SITE)) fs.copyFileSync(path.join(SITE, f), path.join(dst, f))
})
