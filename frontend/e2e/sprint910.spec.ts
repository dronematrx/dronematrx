import fs from 'node:fs'
import path from 'node:path'
import { expect, test, type APIRequestContext, type Page } from '@playwright/test'

/**
 * Sprint 9 / 10 end-to-end suite (runs in CI on every PR, see playwright.ci.config.ts).
 * Seeded by backend/scripts/seed_e2e.py: one user per role and a recorded *simulated* survey.
 * With SHOTS=1 it also writes screenshots to documents/sprint9|10/screenshots.
 */
const API = process.env.E2E_API ?? 'http://localhost:8000'
const PASSWORD = process.env.SEED_PASSWORD ?? 'DroneMatrx@2026'
const USERS = { admin: 'admin@dronematrx.com', operator: 'operator@dronematrx.com', analyst: 'analyst@dronematrx.com', observer: 'observer@dronematrx.com' }
const SHOTS = process.env.SHOTS === '1'
const DOCS = path.resolve(process.cwd(), '..', 'documents')

async function shot(page: Page, sprint: 9 | 10, name: string) {
  if (!SHOTS) return
  const dir = path.join(DOCS, `sprint${sprint}`, 'screenshots')
  fs.mkdirSync(dir, { recursive: true })
  await page.screenshot({ path: path.join(dir, `${name}.png`), fullPage: true })
}

async function login(page: Page, email: string) {
  await page.goto('/login')
  await page.getByLabel('Email').fill(email)
  await page.getByLabel('Password').fill(PASSWORD)
  await page.getByRole('button', { name: 'Sign In' }).click()
  await expect(page).toHaveURL(/\/fleet/)
}

const tokens: Record<string, string> = {}
async function token(request: APIRequestContext, email: string): Promise<string> {
  if (tokens[email]) return tokens[email]
  const r = await request.post(`${API}/auth/login`, { data: { email, password: PASSWORD } })
  expect(r.ok(), await r.text()).toBeTruthy()
  tokens[email] = (await r.json()).access_token
  return tokens[email]
}
const auth = async (request: APIRequestContext, email: string) => ({ Authorization: `Bearer ${await token(request, email)}` })

test.describe.configure({ mode: 'serial' })

test('RBAC: navigation, settings tabs and direct URLs follow the role', async ({ page }) => {
  await login(page, USERS.observer)
  await page.getByLabel('Open navigation').click()
  const nav = page.getByRole('navigation', { name: 'Primary navigation' })
  await expect(nav.getByText('Analyse')).toBeVisible()
  await expect(nav.getByText('Drone Setup')).toHaveCount(0)
  await expect(nav.getByText('Auto Mission')).toHaveCount(0)
  await page.getByLabel('Close navigation').click()
  await page.goto('/settings?tab=users')
  await expect(page.getByTestId('access-denied')).toBeVisible()
  await shot(page, 9, '13_rbac_observer_access_denied')
  await page.goto('/settings')
  await expect(page.getByTestId('settings-tab-audit')).toHaveCount(0)
  await expect(page.getByTestId('settings-tab-organization')).toBeVisible()
  await expect(page.getByTestId('org-save')).toHaveCount(0) // read only
  await page.goto('/analytics')
  await expect(page.getByTestId('kpi-tiles')).toBeVisible()
  await expect(page.getByTestId('chart-coverage-csv')).toHaveCount(0) // observers cannot export
})

test('analytics dashboard: KPIs, drill-down, Gantt, table view and per-chart CSV', async ({ page }) => {
  await login(page, USERS.analyst)
  await page.goto('/analytics')
  await expect(page.getByTestId('kpi-completed').locator('strong')).not.toHaveText('0')
  await expect(page.getByTestId('kpi-precision')).toContainText('%')
  await expect(page.getByTestId('kpi-precision')).toContainText('recall n/a')
  await shot(page, 9, '01_analytics_overview')

  // drill-down: click the coverage bar that has the recorded survey
  const bars = page.getByTestId('coverage-bar')
  const n = await bars.count()
  let found = false
  for (let i = n - 1; i >= 0 && !found; i--) {
    await bars.nth(i).click()
    found = await page.getByTestId('coverage-drilldown').getByText('E2E Recorded Survey').isVisible().catch(() => false)
    if (!found && (await page.getByTestId('coverage-drilldown').isVisible())) await bars.nth(i).click() // deselect
  }
  expect(found).toBeTruthy()
  await shot(page, 9, '02_coverage_drilldown')

  // hover tooltip on the battery chart
  await page.getByTestId('battery').locator('svg rect').last().hover({ position: { x: 200, y: 60 } })
  await expect(page.getByTestId('chart-tooltip')).toBeVisible()
  await shot(page, 9, '03_battery_tooltip')

  // table view
  await page.getByTestId('chart-detections').getByRole('button', { name: /Table/ }).click()
  await expect(page.getByTestId('chart-detections').locator('table')).toContainText('person')

  // per-chart CSV (authorised download, not a URL with a token)
  const [dl] = await Promise.all([page.waitForEvent('download'), page.getByTestId('chart-coverage-csv').click()])
  const file = await dl.path()
  const csv = fs.readFileSync(file as string, 'utf8')
  expect(csv).toContain('# Drone MatrX analytics export')
  expect(csv).toContain('# chart,coverage')

  // Gantt: bars, zoom, click-through to replay
  await expect(page.getByTestId('gantt-bar').first()).toBeVisible()
  await page.getByTestId('gantt-zoom-in').click()
  await shot(page, 9, '04_mission_timeline_gantt')
  await page.getByTestId('range-custom').click()
  await expect(page.getByTestId('range-from')).toBeVisible()
  await page.getByTestId('range-7d').click()
  await page.getByTestId('source-filter').selectOption('hardware')
  await expect(page.getByTestId('kpi-completed').locator('strong')).toHaveText('0') // no real-aircraft flights in the seed
})

test('settings: organization edit is validated, saved and audited', async ({ page }) => {
  await login(page, USERS.admin)
  await page.goto('/settings?tab=organization')
  await page.getByTestId('org-contact_email').fill('not-an-email')
  await page.getByTestId('org-save').click()
  await expect(page.getByRole('alert')).toBeVisible()
  const phone = `+91 79 ${Date.now() % 10_000_000}`
  await page.getByTestId('org-contact_email').fill('ops@example.org')
  await page.getByTestId('org-contact_phone').fill(phone)
  await page.getByTestId('org-save').click()
  await expect(page.getByText('Organization settings saved')).toBeVisible()
  await shot(page, 9, '05_settings_organization')

  await page.goto('/settings?tab=audit')
  await page.getByTestId('audit-action').selectOption('organization_updated')
  await page.getByTestId('audit-apply').click()
  await expect(page.getByTestId('audit-row').first()).toContainText('organization_updated')
  await page.getByTestId('audit-row').first().click()
  await expect(page.locator('pre').first()).toContainText(phone)
  await shot(page, 9, '10_settings_audit_log')
  const [dl] = await Promise.all([page.waitForEvent('download'), page.getByTestId('audit-export').click()])
  expect(fs.readFileSync((await dl.path()) as string, 'utf8')).toContain('event_id,timestamp_utc')
})

test('settings: user lifecycle and invitation acceptance', async ({ page, browser }) => {
  await login(page, USERS.admin)
  await page.goto('/settings?tab=users')
  const email = `e2e-${Date.now()}@example.org`
  await page.getByTestId('user-create-open').click()
  await page.getByTestId('user-email').fill(email)
  await page.getByTestId('user-name').fill('E2E Temp')
  await page.getByTestId('user-role').selectOption('OBSERVER')
  await page.getByTestId('user-password').fill('onlyletters')
  await page.getByTestId('user-submit').click()
  await expect(page.getByRole('alert')).toBeVisible() // policy rejects it
  await page.getByTestId('user-password').fill('Strong-Pass-2026')
  await page.getByTestId('user-submit').click()
  const row = page.locator(`[data-testid="user-row"][data-email="${email}"]`)
  await expect(row).toBeVisible()
  page.once('dialog', (d) => d.accept())
  await row.getByLabel(`Role for ${email}`).selectOption('ANALYST')
  await expect(page.getByText('Role changed')).toBeVisible()
  page.once('dialog', (d) => d.accept())
  await row.getByTestId('user-toggle-active').click()
  await expect(row).toContainText('Deactivated')
  await shot(page, 9, '06_settings_users_roles')

  // invitation: link shown once, accepted in a fresh browser
  const invitee = `invite-${Date.now()}@example.org`
  await page.getByTestId('user-invite-open').click()
  await page.getByTestId('user-email').fill(invitee)
  await page.getByTestId('user-role').selectOption('OPERATOR')
  await page.getByTestId('user-submit').click()
  const link = (await page.getByTestId('invite-link').locator('code').textContent()) ?? ''
  expect(link).toContain('/accept-invite?token=')
  const ctx = await browser.newContext()
  const p2 = await ctx.newPage()
  await p2.goto(new URL(link).pathname + new URL(link).search)
  await p2.getByTestId('invite-password').fill('Invitee-Pass-2026')
  await p2.getByTestId('invite-confirm').fill('Invitee-Pass-2026')
  await p2.getByTestId('invite-submit').click()
  await expect(p2).toHaveURL(/\/fleet/)
  expect(p2.url()).not.toContain('token=')
  await ctx.close()
})

test('settings: plugins, system health', async ({ page }) => {
  await login(page, USERS.admin)
  await page.goto('/settings?tab=plugins')
  const card = page.getByTestId('plugin-map_tiles')
  await expect(card).toBeVisible()
  await expect(page.getByTestId('plugin-hwbridge')).toContainText('HWBRIDGE_TOKEN') // name only, never a value
  await card.getByTestId('plugin-map_tiles-tile_url').fill('http://insecure.example/{z}/{x}/{y}.png')
  await card.getByTestId('plugin-save-map_tiles').click()
  await expect(card.getByRole('alert')).toBeVisible()
  page.once('dialog', (d) => d.accept())
  await page.getByTestId('plugin-toggle-onnx_perception').click()
  await expect(page.getByTestId('plugin-toggle-onnx_perception')).toHaveText('Enable')
  await expect(page.getByTestId('plugin-onnx_perception')).toContainText('disabled')
  await shot(page, 9, '08_settings_plugins')
  await page.getByTestId('plugin-toggle-onnx_perception').click()
  await expect(page.getByTestId('plugin-onnx_perception').getByTestId('plugin-toggle-onnx_perception')).toHaveText('Disable')

  await page.goto('/settings?tab=health')
  await expect(page.getByTestId('health-database')).toHaveAttribute('data-status', 'ok')
  await expect(page.getByTestId('health-uav')).toBeVisible()
  await shot(page, 9, '09_settings_system_health')

  // geofence library (Sprint 8 editor, now a settings tab): seeded zones listed and drawn
  await page.goto('/settings?tab=geofences')
  await expect(page.locator('path.leaflet-interactive').first()).toBeVisible()
  await expect(page.getByText('No geofences.')).toHaveCount(0)
  await shot(page, 9, '07_settings_geofence_library')
})

test('notifications: real-time toast under 500 ms, bell count, center, mark all read', async ({ page, request }) => {
  await login(page, USERS.operator)
  await page.goto('/missions')
  await expect.poll(() => page.evaluate(() => (window as unknown as { __dmToastTimings?: unknown[] }).__dmToastTimings !== undefined)).toBeTruthy()
  await page.waitForTimeout(1500) // websocket connected
  const h = await auth(request, USERS.operator)
  const latencies: number[] = []
  for (let i = 0; i < 5; i++) {
    const m = await (await request.post(`${API}/missions`, { headers: h, data: { name: `E2E notify ${Date.now()}-${i}` } })).json()
    const sentAt = Date.now()
    const r = await request.post(`${API}/missions/${m.id}/transition`, { headers: h, data: { target_state: 'aborted' } })
    expect(r.ok()).toBeTruthy()
    // the toast for *this* mission (an earlier iteration's toast must not be counted)
    const shown = await page.waitForFunction((id) => {
      const t = (window as unknown as { __dmToastTimings: { mission_id: string | null; created_at: string; shownAt: number }[] }).__dmToastTimings
      return t.find((x) => x.mission_id === id) ?? null
    }, m.id, { timeout: 5000 }).then((x) => x.jsonValue())
    const t = shown as { created_at: string; shownAt: number }
    latencies.push(t.shownAt - Date.parse(t.created_at))
    expect(t.shownAt - sentAt).toBeLessThan(2000) // request + commit + delivery
  }
  latencies.sort((a, b) => a - b)
  console.log(`toast latency (server commit → toast) ms: ${JSON.stringify(latencies)}`)
  fs.mkdirSync(path.join(process.cwd(), 'test-results'), { recursive: true })
  fs.writeFileSync(path.join(process.cwd(), 'test-results', 'toast-latency.json'), JSON.stringify({ latencies_ms: latencies, p50: latencies[2], max: latencies[4] }))
  expect(latencies[4]).toBeLessThan(500)
  await expect(page.getByTestId('toast').first()).toBeVisible()
  await shot(page, 9, '11_notification_toast')
  await expect(page.getByTestId('unread-count')).toBeVisible()
  await page.getByTestId('notification-bell').click()
  await expect(page.getByTestId('notification-item').first()).toContainText('E2E notify')
  await shot(page, 9, '12_notification_center')
  await page.getByTestId('mark-all-read').click()
  await expect(page.getByTestId('unread-count')).toHaveCount(0)
})

test('offline: note queued while offline is synced on reconnect and stored as a mission event', async ({ page, context, request }) => {
  await login(page, USERS.operator)
  await page.goto('/missions')
  await page.getByTestId('mission-row').filter({ hasText: 'E2E Recorded Survey' }).first().click()
  await expect(page.getByTestId('offline-panel')).toBeVisible()
  await context.setOffline(true)
  await expect(page.getByTestId('offline-badge')).toBeVisible()
  const text = `Offline field note ${Date.now()}`
  await page.getByTestId('offline-note').fill(text)
  await page.getByTestId('offline-note-add').click()
  await expect(page.getByTestId('offline-queue-count')).toHaveText('1 queued')
  await expect(page.getByTestId('offline-badge')).toContainText('1 queued')
  await shot(page, 10, '07_offline_note_queued')
  await context.setOffline(false)
  await expect(page.getByTestId('offline-queue-count')).toHaveText('0 queued', { timeout: 15_000 })
  await shot(page, 10, '08_offline_synced')
  const h = await auth(request, USERS.operator)
  // The note is a mission flight event (source operator, flagged offline). It is written days
  // after the recorded flight, so it is outside the replay window; check the event log.
  const events = await (await request.get(`${API}/safety/events?limit=50`, { headers: h })).json()
  const note = events.find((e: { kind: string; message: string }) => e.kind === 'operator_note' && e.message === text)
  expect(note, JSON.stringify(events.slice(0, 3))).toBeTruthy()
  expect(note.source).toBe('operator')
  expect(note.details.offline).toBe(true)
})

test('logout revokes the session and wipes offline data', async ({ page, browser }) => {
  // a second signed-in browser of the same user (another device)
  const other = await browser.newContext()
  const otherPage = await other.newPage()
  await login(otherPage, USERS.analyst)
  await login(page, USERS.analyst)
  const tokenBefore = await page.evaluate(() => localStorage.getItem('dronematrx.access_token'))
  expect(tokenBefore).toBeTruthy()
  await page.getByRole('button', { name: 'Log out' }).click()
  // the wipe runs asynchronously after the click; it must settle at empty and stay empty
  const offlineCounts = () => page.evaluate(async () => {
    const req = indexedDB.open('dronematrx-offline')
    const db: IDBDatabase = await new Promise((res, rej) => { req.onsuccess = () => res(req.result); req.onerror = () => rej(req.error) })
    const count = (s: string) => new Promise<number>((res) => { const r = db.transaction(s).objectStore(s).count(); r.onsuccess = () => res(r.result) })
    const out = { kv: await count('kv'), ops: await count('ops') }
    db.close()
    return out
  })
  await expect.poll(offlineCounts, { timeout: 5_000 }).toEqual({ kv: 0, ops: 0 })
  await page.waitForTimeout(1_000)
  expect(await offlineCounts()).toEqual({ kv: 0, ops: 0 })
  expect(await page.evaluate(() => localStorage.getItem('dronematrx.access_token'))).toBeNull()
  // the old token is refused by the server even though it has not expired
  await expect.poll(async () => (await page.request.get(`${API}/auth/me`, { headers: { Authorization: `Bearer ${tokenBefore}` } })).status()).toBe(401)
  // the other device's live socket is closed (4401) and it returns to the login page
  // without any user action
  await expect(otherPage).toHaveURL(/\/login/, { timeout: 15_000 })
  await other.close()
})
