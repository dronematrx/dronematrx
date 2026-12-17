import { defineConfig, devices } from '@playwright/test'

/**
 * Sprint 10.1 CI suite: isolated database (scripts/seed_e2e.py), its own API and Vite
 * ports so it never touches a developer's running stack.
 *
 *   DATABASE_URL=...dronematrx_e2e python scripts/seed_e2e.py   (in backend/)
 *   npx playwright test -c playwright.ci.config.ts
 */
const python = process.env.E2E_PYTHON ?? (process.platform === 'win32' ? String.raw`venv\Scripts\python` : 'python')
const API_PORT = 8010
const WEB_PORT = 5180
const DB = process.env.E2E_DATABASE_URL ?? 'postgresql+psycopg2://dronematrx:dronematrx@localhost:5433/dronematrx_e2e'
process.env.E2E_API = `http://localhost:${API_PORT}`

export default defineConfig({
  testDir: './e2e',
  testMatch: /sprint(910|11)\.spec\.ts/,
  timeout: 90_000,
  globalTimeout: 9 * 60_000,
  expect: { timeout: 15_000 },
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [['list'], ['html', { open: 'never' }], ['json', { outputFile: 'test-results/e2e.json' }]] : [['list'], ['json', { outputFile: 'test-results/e2e.json' }]],
  use: {
    baseURL: `http://localhost:${WEB_PORT}`,
    viewport: { width: 1600, height: 1000 },
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
    video: process.env.RECORD === '1' ? { mode: 'on', size: { width: 1280, height: 800 } } : 'off',
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'], viewport: { width: 1600, height: 1000 } } }],
  webServer: [
    {
      command: `${python} -m uvicorn app.main:app --port ${API_PORT}`,
      cwd: '../backend',
      url: `http://localhost:${API_PORT}/health`,
      reuseExistingServer: false,
      timeout: 90_000,
      env: {
        DATABASE_URL: DB,
        CORS_ORIGINS: `["http://localhost:${WEB_PORT}"]`,
        PERCEPTION_WORKER_ENABLED: 'false',
        // own NATS durables, so a developer's running backend keeps its messages
        NATS_CONSUMER_TAG: 'e2e',
      },
    },
    {
      command: `npx vite --port ${WEB_PORT} --strictPort`,
      url: `http://localhost:${WEB_PORT}`,
      reuseExistingServer: false,
      timeout: 90_000,
      env: { VITE_API_BASE_URL: `http://localhost:${API_PORT}`, VITE_WS_BASE_URL: `ws://localhost:${API_PORT}` },
    },
  ],
})
