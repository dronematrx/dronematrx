import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError, errorMessage } from '../api/client'
import { createApiKey, listApiKeys, rotateApiKey } from '../api/apiKeys'

const reply = (status: number, body: unknown) => {
  const f = vi.fn(async () => new Response(JSON.stringify(body), { status }))
  vi.stubGlobal('fetch', f)
  return f as unknown as { mock: { calls: [string, RequestInit][] } }
}
beforeEach(() => {
  vi.stubGlobal('window', globalThis)
  vi.stubGlobal('localStorage', { getItem: () => 'token' })
})
afterEach(() => vi.unstubAllGlobals())

describe('public API errors', () => {
  it('shows the message, or the fields that were refused', () => {
    expect(errorMessage({ error: { code: 'X', message: 'Nope', details: null } }, 'f')).toBe('Nope')
    expect(errorMessage({ error: { code: 'VALIDATION_ERROR', message: 'The request is not valid', details: [{ field: 'name', message: 'too short' }] } }, 'f')).toBe('name: too short')
    expect(errorMessage({ error: { message: 'Not ready', details: { missing: ['area'] } } }, 'f')).toBe('Not ready')
  })
  it('still understands the internal format', () => {
    expect(errorMessage({ detail: 'old' }, 'f')).toBe('old')
    expect(errorMessage(undefined, 'f')).toBe('f')
  })
  it('keeps the machine-readable code', async () => {
    reply(409, { error: { code: 'API_KEY_LIMIT', message: 'Too many', details: null, request_id: 'r' } })
    const e = await createApiKey({ name: 'x', role: 'OBSERVER', expires_in_days: 30 }).catch((x) => x)
    expect(e).toBeInstanceOf(ApiError)
    expect([e.status, e.code, e.message]).toEqual([409, 'API_KEY_LIMIT', 'Too many'])
  })
})

describe('API keys', () => {
  it('unwraps the response envelope and uses /api/v1', async () => {
    const f = reply(201, { data: { id: '1', api_key: 'dmx_a_b' } })
    expect((await createApiKey({ name: 'x', role: 'ANALYST', expires_in_days: null })).api_key).toBe('dmx_a_b')
    expect(f.mock.calls[0][0]).toMatch(/\/api\/v1\/api-keys$/)
    expect(JSON.parse(String(f.mock.calls[0][1].body))).toEqual({ name: 'x', role: 'ANALYST', expires_in_days: null })
    await rotateApiKey('7', 24)
    expect(f.mock.calls[1][0]).toMatch(/\/api-keys\/7\/rotate$/)
    expect(JSON.parse(String(f.mock.calls[1][1].body))).toEqual({ overlap_hours: 24 })
  })
  it('keeps the pagination of a list', async () => {
    reply(200, { data: [], pagination: { page: 2, page_size: 50, total: 60, total_pages: 2 } })
    expect((await listApiKeys(2)).pagination.total).toBe(60)
  })
})
