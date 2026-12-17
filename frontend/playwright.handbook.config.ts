import ci from './playwright.ci.config'

/**
 * Screenshots and recordings for the operator handbook (docs-site) and documents/sprint11.
 * Real application, real PX4 SITL flight; needs the simhost container, MinIO and internet (map tiles).
 *
 *   createdb dronematrx_handbook; DATABASE_URL=...dronematrx_handbook alembic upgrade head && python scripts/seed.py
 *   E2E_DATABASE_URL=...dronematrx_handbook npx playwright test -c playwright.handbook.config.ts
 */
const servers = (Array.isArray(ci.webServer) ? ci.webServer : [ci.webServer!]).map((s) => ({ ...s, env: { ...s.env, VITE_SHOW_DEMO_ACCOUNTS: 'false' } }))

export default {
  ...ci,
  testMatch: /handbook\.spec\.ts/,
  webServer: servers,
  timeout: 20 * 60_000,
  globalTimeout: 45 * 60_000,
  use: { ...ci.use, actionTimeout: 30_000, video: { mode: 'on' as const, size: { width: 1600, height: 1000 } } },
  projects: [{ name: 'chromium', use: { ...ci.projects![0].use, viewport: { width: 1600, height: 1000 } } }],
}
