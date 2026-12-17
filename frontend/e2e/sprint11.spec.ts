import { expect, test, type Page } from '@playwright/test'

/** Sprint 11 in the browser: API key management, and the key really working against the public API. */
const API = process.env.E2E_API ?? 'http://localhost:8000'
const V1 = `${API}/api/v1`
const PASSWORD = process.env.SEED_PASSWORD ?? 'DroneMatrx@2026'

async function login(page: Page, email: string) {
  await page.goto('/login')
  await page.getByLabel('Email').fill(email)
  await page.getByLabel('Password').fill(PASSWORD)
  await page.getByRole('button', { name: 'Sign In' }).click()
  await expect(page).toHaveURL(/\/fleet/)
}

test('API keys: create, use, rotate, revoke', async ({ page, request }) => {
  const name = `E2E ${Date.now()}`
  const status = async (key: string) => (await request.get(`${V1}/me`, { headers: { 'X-API-Key': key } })).status()
  await login(page, 'admin@dronematrx.com')
  await page.goto('/settings?tab=api-keys')
  await page.getByTestId('key-create-open').click()
  await page.getByTestId('key-name').fill(name)
  await page.getByTestId('key-role').selectOption('ANALYST')
  await page.getByTestId('key-submit').click()
  const key = (await page.getByTestId('key-secret').textContent())!.trim()
  expect(key).toMatch(/^dmx_[0-9a-f]{8}_/)
  expect(await status(key)).toBe(200)
  const me = await (await request.get(`${V1}/me`, { headers: { 'X-API-Key': key } })).json()
  expect([me.data.role, me.data.api_key_name]).toEqual(['ANALYST', name])
  expect((await request.post(`${V1}/missions`, { headers: { 'X-API-Key': key }, data: { name: 'x' } })).status()).toBe(403)

  // shown once: after a reload neither the page nor the list response contains the secret
  const list = page.waitForResponse((r) => r.url().includes('/api/v1/api-keys') && r.request().method() === 'GET')
  await page.reload()
  expect(await (await list).text()).not.toContain(key.split('_')[2])
  await expect(page.getByTestId('key-created')).toHaveCount(0)
  const row = page.locator(`[data-testid=key-row][data-name="${name}"]`)
  await expect(row).toHaveCount(1)
  await expect(row.locator('td').nth(7)).toHaveText('3')

  await row.getByTestId('key-rotate').click()
  await page.getByTestId('key-overlap').selectOption('0')
  await page.getByTestId('key-rotate-submit').click()
  const key2 = (await page.getByTestId('key-secret').textContent())!.trim()
  expect(key2).not.toBe(key)
  expect([await status(key), await status(key2)]).toEqual([401, 200])
  await page.getByTestId('key-hide').click()

  page.once('dialog', (d) => void d.accept())
  await page.locator(`[data-testid=key-row][data-name="${name}"][data-state=active]`).getByTestId('key-revoke').click()
  await expect(row.and(page.locator('[data-state=revoked]'))).toHaveCount(2)
  expect(await status(key2)).toBe(401)
})

test('API keys are for administrators only', async ({ page }) => {
  await login(page, 'operator@dronematrx.com')
  await page.goto('/settings')
  await expect(page.getByTestId('settings-tab-organization')).toBeVisible()
  await expect(page.getByTestId('settings-tab-api-keys')).toHaveCount(0)
  await page.goto('/settings?tab=api-keys')
  await expect(page.getByTestId('access-denied')).toBeVisible()
})

test('a browser application can use the API and the stream (CORS, first-message authentication)', async ({ page, request }) => {
  const admin = { Authorization: `Bearer ${(await (await request.post(`${API}/auth/login`, { data: { email: 'admin@dronematrx.com', password: PASSWORD } })).json()).access_token}` }
  const { data } = await (await request.post(`${V1}/api-keys`, { headers: admin, data: { name: 'browser', role: 'OPERATOR', expires_in_days: 1 } })).json()
  await page.goto('/login') // an allowed origin
  const got = await page.evaluate(async ([v1, key]) => {
    const ws = new WebSocket(`${v1.replace('http', 'ws')}/stream`)
    const seen: string[] = []
    const event = new Promise<{ event: string; message: string }>((resolve, reject) => {
      setTimeout(() => reject(new Error(`timeout: ${seen}`)), 15000)
      ws.onopen = () => ws.send(JSON.stringify({ action: 'auth', api_key: key }))
      ws.onmessage = async (e) => {
        const m = JSON.parse(e.data)
        seen.push(m.type)
        if (m.type === 'welcome') ws.send(JSON.stringify({ action: 'subscribe', channels: ['events'], events: ['mission.created'] }))
        if (m.type === 'subscribed') await fetch(`${v1}/missions`, { method: 'POST', headers: { 'X-API-Key': key, 'Content-Type': 'application/json' }, body: '{"name":"From a browser"}' })
        if (m.type === 'event') resolve(m)
      }
    })
    const m = await event
    ws.close()
    const r = await fetch(`${v1}/missions?q=From a browser`, { headers: { 'X-API-Key': key } })
    return { event: m.event, message: m.message, limit: r.headers.get('X-RateLimit-Limit'), id: (await r.json()).data[0].id }
  }, [V1, data.api_key])
  expect(got.event).toBe('mission.created')
  expect(got.message).toContain('From a browser')
  expect(Number(got.limit)).toBeGreaterThan(0) // readable cross-origin
  await request.delete(`${API}/missions/${got.id}`, { headers: admin })
  await request.delete(`${V1}/api-keys/${data.id}`, { headers: admin })
})
