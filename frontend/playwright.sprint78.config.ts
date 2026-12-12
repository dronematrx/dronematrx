import { defineConfig, devices } from '@playwright/test'

/**
 * Sprint 7/8 evidence walkthrough against the running stack (API on :8000,
 * Vite on :5173). Writes screenshots to documents/sprint7|8/screenshots and
 * per-test videos to documents/sprint7|8/recordings (kept out of git).
 *
 *   npx playwright test -c playwright.sprint78.config.ts
 */
export default defineConfig({
  testDir: './e2e',
  testMatch: /sprint78\.spec\.ts/,
  timeout: 10 * 60_000,
  expect: { timeout: 30_000 },
  workers: 1,
  retries: 0,
  reporter: [['list']],
  use: {
    baseURL: 'http://localhost:5173',
    viewport: { width: 1600, height: 1000 },
    actionTimeout: 30_000,
    navigationTimeout: 60_000,
    video: { mode: 'on', size: { width: 1280, height: 800 } },
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'], viewport: { width: 1600, height: 1000 } } }],
})
