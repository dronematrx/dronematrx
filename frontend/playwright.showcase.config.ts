import { defineConfig, devices } from '@playwright/test'

/** Showcase footage (1920x1080) of the running app. Output: documents/showcase/raw (not in git). */
export default defineConfig({
  testDir: './e2e',
  testMatch: /showcase\.spec\.ts/,
  timeout: 15 * 60_000,
  expect: { timeout: 30_000 },
  workers: 1,
  retries: 0,
  reporter: [['list']],
  use: {
    baseURL: 'http://localhost:5173',
    actionTimeout: 30_000,
    navigationTimeout: 60_000,
    video: { mode: 'on', size: { width: 1920, height: 1080 } },
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'], viewport: { width: 1920, height: 1080 }, deviceScaleFactor: 1 } }],
})
