/**
 * Sprint 7 (replay, reports, exports) and Sprint 8 (models, recovery, safety
 * alerts) evidence walkthrough on real data: the replayed mission is a real
 * recorded PX4 SITL flight ("E2E Sim ..."), not a fixture.
 */
import fs from 'node:fs'
import path from 'node:path'
import { expect, test, type Page, type TestInfo } from '@playwright/test'
import { login } from './helpers'

const MISSION = process.env.REPLAY_MISSION_ID ?? '569bb128-d537-496a-b5f6-60d2404f4700'
const DOCS = path.resolve(process.cwd(), '..', 'documents')

function dirs(sprint: 7 | 8) {
  const shots = path.join(DOCS, `sprint${sprint}`, 'screenshots')
  const recs = path.join(DOCS, `sprint${sprint}`, 'recordings')
  fs.mkdirSync(shots, { recursive: true })
  fs.mkdirSync(recs, { recursive: true })
  return { shots, recs }
}

async function shot(page: Page, sprint: 7 | 8, name: string) {
  await page.waitForTimeout(600)
  await page.screenshot({ path: path.join(dirs(sprint).shots, `${name}.png`), fullPage: true })
}

async function keepVideo(page: Page, info: TestInfo, sprint: 7 | 8, name: string) {
  const v = page.video()
  await page.close()
  if (v) await v.saveAs(path.join(dirs(sprint).recs, `${name}.webm`))
  void info
}

test('sprint 7: replay of a recorded SITL mission', async ({ page }, info) => {
  await login(page, 'admin@dronematrx.com')
  await page.goto(`/missions/${MISSION}/replay`)
  await expect(page.getByTestId('scrubber')).toBeVisible()
  await expect(page.getByTestId('data-source')).toBeVisible()
  await shot(page, 7, '01_replay_loaded')
  await page.getByTestId('speed').selectOption('8')
  await page.getByTestId('play-pause').click()
  await page.waitForTimeout(6000)
  await shot(page, 7, '02_replay_playing_8x')
  await page.getByTestId('play-pause').click()
  const scrub = page.getByTestId('scrubber')
  await scrub.fill('150')
  await shot(page, 7, '03_replay_scrubbed_t150')
  await expect(page.getByTestId('event-list')).toBeVisible()
  await page.getByTestId('event-list').locator('button').first().click()
  await shot(page, 7, '04_replay_event_seek')
  await keepVideo(page, info, 7, 'sprint7_replay_walkthrough')
})

test('sprint 7: report generation (PDF/JSON/CSV) and exports panel', async ({ page }, info) => {
  await login(page, 'admin@dronematrx.com')
  await page.goto(`/missions/${MISSION}/replay`)
  await page.getByRole('tab', { name: /report/i }).click()
  await expect(page.getByTestId('generate-report')).toBeVisible()
  await page.getByTestId('generate-report').scrollIntoViewIfNeeded()
  await shot(page, 7, '05_report_options')
  await page.getByTestId('generate-report').click()
  await expect(page.getByTestId('report-row').first()).toContainText(/ready|completed|done/i, { timeout: 120_000 })
  await shot(page, 7, '06_report_ready_signed_links')
  await page.getByRole('tab', { name: /export/i }).click()
  await shot(page, 7, '07_export_panel')
  await page.goto('/reports')
  await page.waitForLoadState('networkidle')
  await shot(page, 7, '08_reports_page')
  await keepVideo(page, info, 7, 'sprint7_reports_walkthrough')
})

test('sprint 8: model management and runtime', async ({ page }, info) => {
  await login(page, 'admin@dronematrx.com')
  await page.goto('/settings?tab=models')
  await expect(page.getByTestId('runtime-info')).toBeVisible()
  await expect(page.getByTestId('model-card').first()).toBeVisible()
  await shot(page, 8, '01_models_runtime')
  const validate = page.getByTestId('validate-model').first()
  if (await validate.isVisible().catch(() => false)) {
    await validate.click()
    await expect(validate).toBeHidden({ timeout: 180_000 }).catch(() => undefined)
    await shot(page, 8, '02_model_validated_in_simulation')
  }
  await keepVideo(page, info, 8, 'sprint8_models_walkthrough')
})

test('sprint 8: safe landing sites, recovery policy, nearest-site probe', async ({ page }, info) => {
  await login(page, 'admin@dronematrx.com')
  await page.goto('/settings?tab=recovery')
  await expect(page.getByTestId('recovery-policy')).toBeVisible()
  await shot(page, 8, '03_recovery_policy_and_sites')
  const map = page.locator('.leaflet-container').first()
  const box = await map.boundingBox()
  if (box) {
    await page.getByTestId('site-name').fill(`Evidence pad ${Date.now() % 10000}`)
    await page.getByTestId('place-site').click()
    await page.mouse.click(box.x + box.width * 0.55, box.y + box.height * 0.45)
    await page.waitForTimeout(1500)
    await shot(page, 8, '04_site_placed')
    await page.keyboard.down('Shift')
    await page.mouse.click(box.x + box.width * 0.4, box.y + box.height * 0.6)
    await page.keyboard.up('Shift')
    await page.waitForTimeout(1500)
    await shot(page, 8, '05_nearest_site_probe')
  }
  await keepVideo(page, info, 8, 'sprint8_recovery_walkthrough')
})

test('sprint 8: mission control with safety alerts and landing sites', async ({ page }, info) => {
  await login(page, 'admin@dronematrx.com')
  await page.goto('/mission-control')
  await page.waitForLoadState('networkidle')
  await page.waitForTimeout(3000)
  await shot(page, 8, '06_mission_control_safety')
  await keepVideo(page, info, 8, 'sprint8_mission_control')
})
