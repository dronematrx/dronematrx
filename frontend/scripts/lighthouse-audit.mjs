// Sprint 10.3 — Lighthouse audit of the production build, signed-in pages included.
//
//   1. backend on :8010 (e2e DB), `vite build` with VITE_API_BASE_URL=http://localhost:8010
//   2. `npx vite preview --port 5180 --strictPort`
//   3. node scripts/lighthouse-audit.mjs [--out ../documents/sprint10/performance/lighthouse]
//
// Chromium comes from Playwright. Lighthouse attaches over the DevTools port to the same
// browser that signed in, with storage reset disabled, so the token stays in localStorage.
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import lighthouse from 'lighthouse'
import desktopConfig from 'lighthouse/core/config/desktop-config.js'
import { chromium } from '@playwright/test'

const args = process.argv.slice(2)
const opt = (name, dflt) => {
  const i = args.indexOf(`--${name}`)
  return i >= 0 ? args[i + 1] : dflt
}
const BASE = opt('base', 'http://localhost:5180')
const OUT = path.resolve(opt('out', '../documents/sprint10/performance/lighthouse'))
const EMAIL = opt('email', 'admin@dronematrx.com')
const PASSWORD = process.env.SEED_PASSWORD ?? 'DroneMatrx@2026'
const PORT = Number(opt('port', '9223'))

const PUBLIC = ['/', '/login']
const SIGNED_IN = ['/fleet', '/map', '/missions', '/analytics', '/reports', '/settings']

fs.mkdirSync(OUT, { recursive: true })
// A persistent context is the browser's default context, the one Lighthouse opens its
// tab in; browser.newContext() would be a separate (incognito) context without the token.
const userDataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'dm-lh-'))
const context = await chromium.launchPersistentContext(userDataDir, { headless: true, args: [`--remote-debugging-port=${PORT}`] })
const browser = context

async function audit(route, formFactor) {
  const flags = { port: PORT, output: ['json', 'html'], logLevel: 'error', disableStorageReset: true }
  const config = formFactor === 'desktop' ? desktopConfig : undefined
  const result = await lighthouse(BASE + route, flags, config)
  const lhr = result.lhr
  const name = `${formFactor}${route === '/' ? '_landing' : route.replaceAll('/', '_')}`
  fs.writeFileSync(path.join(OUT, `${name}.report.html`), result.report[1])
  const keep = {
    url: lhr.finalDisplayedUrl,
    formFactor,
    fetchTime: lhr.fetchTime,
    lighthouseVersion: lhr.lighthouseVersion,
    scores: Object.fromEntries(Object.entries(lhr.categories).map(([k, c]) => [k, Math.round(c.score * 100)])),
    metrics: Object.fromEntries(
      ['first-contentful-paint', 'largest-contentful-paint', 'total-blocking-time', 'cumulative-layout-shift', 'speed-index', 'interactive']
        .map((id) => [id, lhr.audits[id]?.displayValue ?? null]),
    ),
    totalByteWeight: lhr.audits['total-byte-weight']?.numericValue ?? null,
    failedAudits: Object.values(lhr.audits)
      .filter((a) => a.score !== null && a.score < 0.9 && a.scoreDisplayMode !== 'informative' && a.scoreDisplayMode !== 'manual')
      .map((a) => ({ id: a.id, title: a.title, score: a.score, displayValue: a.displayValue ?? null })),
  }
  fs.writeFileSync(path.join(OUT, `${name}.summary.json`), JSON.stringify(keep, null, 2))
  return keep
}

const results = []
try {
  for (const r of PUBLIC) {
    results.push(await audit(r, 'desktop'))
    results.push(await audit(r, 'mobile'))
  }
  const page = await context.newPage()
  await page.goto(BASE + '/login')
  await page.getByLabel('Email').fill(EMAIL)
  await page.getByLabel('Password').fill(PASSWORD)
  await page.getByRole('button', { name: 'Sign In' }).click()
  await page.waitForURL(/\/fleet/)
  for (const r of SIGNED_IN) results.push(await audit(r, 'desktop'))
} finally {
  await browser.close()
}

const table = results.map((r) => ({ page: new URL(r.url).pathname, form: r.formFactor, ...r.scores, LCP: r.metrics['largest-contentful-paint'], TBT: r.metrics['total-blocking-time'], CLS: r.metrics['cumulative-layout-shift'] }))
console.table(table)
fs.writeFileSync(path.join(OUT, 'summary.json'), JSON.stringify(table, null, 2))
