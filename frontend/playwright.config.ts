import { defineConfig, devices } from '@playwright/test'

/**
 * E2E against the real stack: FastAPI + PostGIS (seeded dev database) and
 * the Vite dev server. Prerequisites: `docker compose up -d`, migrations and
 * `python scripts/seed.py` in backend/. Servers are started here unless
 * already running (reuseExistingServer).
 */
const python = process.platform === 'win32' ? String.raw`venv\Scripts\python` : 'venv/bin/python'

export default defineConfig({
  testDir: './e2e',
  // Sprint 6 needs the SITL bench + fake camera set up by playwright.sprint6.config.ts.
  testIgnore: /(sprint6\.|sprint910\.|hardware-walkthrough|drone-setup-walkthrough|auto-mission-walkthrough)/,
  timeout: 120_000,
  expect: { timeout: 15_000 },
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [['list']],
  use: {
    baseURL: 'http://localhost:5173',
    viewport: { width: 1600, height: 1000 },
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'], viewport: { width: 1600, height: 1000 } } }],
  webServer: [
    {
      command: `${python} -m uvicorn app.main:app --port 8000`,
      cwd: '../backend',
      url: 'http://localhost:8000/health',
      reuseExistingServer: true,
      timeout: 60_000,
    },
    {
      command: 'npm run dev -- --port 5173 --strictPort',
      url: 'http://localhost:5173',
      reuseExistingServer: true,
      timeout: 60_000,
    },
  ],
})
