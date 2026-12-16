import { beforeEach, describe, expect, it, vi } from 'vitest'
import { customRange, MAX_RANGE_DAYS, presetRange, suggestedBucket, toDateInput } from '../lib/dateRange'
import { fmtBucket, fmtNum, niceMax, ticks } from '../components/charts/theme'
import { hasPermission } from '../lib/permissions'
import { qs } from '../api/download'
import type { AppNotification } from '../api/system'

// ---------------------------------------------------------------- offline db + api mocks
const store = new Map<string, Record<string, unknown>>()
vi.mock('../offline/db', () => ({
  enqueue: vi.fn(async (op: { client_op_id: string }) => void store.set(op.client_op_id, { ...op })),
  listOps: vi.fn(async (owner?: string) => [...store.values()].filter((o) => !owner || o.owner === owner).sort((a, b) => String(a.occurred_at).localeCompare(String(b.occurred_at)))),
  removeOp: vi.fn(async (id: string) => void store.delete(id)),
  saveSnapshot: vi.fn(async () => undefined),
}))
const syncOps = vi.fn()
vi.mock('../api/offline', () => ({ syncOps: (...a: unknown[]) => syncOps(...a), getSnapshot: vi.fn() }))
vi.mock('../api/system', () => ({
  listNotifications: vi.fn(async () => ({ items: [], total: 0, unread: 0, page: 1, page_size: 50 })),
  markRead: vi.fn(async () => ({ updated: 1, unread: 0 })),
  markAllRead: vi.fn(async () => ({ updated: 1, unread: 0 })),
  archiveNotifications: vi.fn(async () => ({ updated: 1, unread: 0 })),
}))

describe('date range picker logic', () => {
  it('presets end now and span the preset', () => {
    const now = new Date('2026-12-15T10:00:00Z')
    const r = presetRange('7d', now)
    expect(r.end).toBe(now.toISOString())
    expect((Date.parse(r.end) - Date.parse(r.start)) / 86_400_000).toBe(7)
  })
  it('custom range is inclusive of the end day', () => {
    const r = customRange('2026-12-01', '2026-12-01')
    expect(typeof r).toBe('object')
    if (typeof r === 'object') expect((Date.parse(r.end) - Date.parse(r.start)) / 86_400_000).toBeCloseTo(1, 1)
  })
  it('rejects reversed, malformed and too-long ranges', () => {
    expect(customRange('2026-12-10', '2026-12-01')).toBe('End date is before start date')
    expect(customRange('2026-1-1', '2026-12-01')).toBe('Pick both dates')
    expect(customRange('2020-01-01', '2026-01-01')).toBe(`Range is limited to ${MAX_RANGE_DAYS} days`)
  })
  it('suggests a bucket size that keeps charts readable', () => {
    expect(suggestedBucket(presetRange('7d'))).toBe('day')
    expect(suggestedBucket(presetRange('90d'))).toBe('week')
    expect(suggestedBucket(presetRange('365d'))).toBe('month')
  })
  it('formats dates for <input type=date>', () => {
    expect(toDateInput(new Date(2026, 0, 5, 12).toISOString())).toBe('2026-01-05')
  })
})

describe('chart helpers', () => {
  it('niceMax rounds up to 1/2/2.5/5/10 steps and never returns 0', () => {
    expect(niceMax(0)).toBe(1)
    expect(niceMax(0.37)).toBeCloseTo(0.5)
    expect(niceMax(7)).toBe(10)
    expect(niceMax(23)).toBe(25)
    expect(niceMax(101)).toBe(200)
  })
  it('ticks are evenly spaced from 0 to max', () => {
    expect(ticks(100)).toEqual([0, 25, 50, 75, 100])
  })
  it('null is shown as a dash, not zero', () => {
    expect(fmtNum(null)).toBe('—')
    expect(fmtNum(Number.NaN)).toBe('—')
  })
  it('bucket labels', () => {
    expect(fmtBucket('2026-12-01T00:00:00+05:30', 'month')).toBe('2026-12')
    expect(fmtBucket('2026-12-07T00:00:00+05:30', 'day')).toBe('12-07')
  })
})

describe('permissions and query strings', () => {
  it('permission check is exact and safe without a list', () => {
    expect(hasPermission(['analytics.view'], 'analytics.view')).toBe(true)
    expect(hasPermission(['analytics.view'], 'analytics.export')).toBe(false)
    expect(hasPermission(undefined, 'analytics.view')).toBe(false)
  })
  it('qs drops empty values and encodes the rest', () => {
    expect(qs({ a: 'x y', b: '', c: undefined, d: null, e: 0, f: false })).toBe('?a=x+y&e=0&f=false')
    expect(qs({})).toBe('')
  })
})

describe('store-and-forward sync queue', () => {
  beforeEach(() => {
    store.clear()
    syncOps.mockReset()
  })

  it('queues offline, sends in order on flush, removes applied, keeps conflicts', async () => {
    const { useOfflineStore } = await import('../offline/sync')
    useOfflineStore.setState({ online: false, queue: [], syncing: false })
    const s = useOfflineStore.getState()
    const a = await s.queueOp('u1', 'mission_note', { mission_id: 'm1', text: 'first' })
    await new Promise((r) => setTimeout(r, 2))
    const b = await s.queueOp('u1', 'mission_update', { mission_id: 'm1', base_updated_at: 't0', changes: { name: 'x' } })
    expect(syncOps).not.toHaveBeenCalled() // offline: nothing sent
    expect(useOfflineStore.getState().queue.map((o) => o.client_op_id)).toEqual([a.client_op_id, b.client_op_id])

    syncOps.mockResolvedValueOnce({ results: [
      { client_op_id: a.client_op_id, status: 'applied', result: {} },
      { client_op_id: b.client_op_id, status: 'conflict', result: { reason: 'changed', server: { name: 'srv', updated_at: 't1', status: 'planning' } } },
    ] })
    useOfflineStore.setState({ online: true })
    const counts = await useOfflineStore.getState().flush('u1')
    expect(counts).toEqual({ applied: 1, conflict: 1, rejected: 0 })
    const sent = syncOps.mock.calls[0][0] as { client_op_id: string }[]
    expect(sent.map((o) => o.client_op_id)).toEqual([a.client_op_id, b.client_op_id])
    expect(Object.keys(sent[0]).sort()).toEqual(['client_op_id', 'kind', 'occurred_at', 'payload']) // no owner/state leaked
    const q = useOfflineStore.getState().queue
    expect(q).toHaveLength(1)
    expect(q[0].state).toBe('conflict')
  })

  it('network failure keeps ops pending for retry', async () => {
    const { useOfflineStore } = await import('../offline/sync')
    useOfflineStore.setState({ online: false, queue: [], syncing: false })
    await useOfflineStore.getState().queueOp('u1', 'mission_note', { mission_id: 'm1', text: 'n' })
    syncOps.mockRejectedValueOnce(new Error('Cannot reach the mission server'))
    useOfflineStore.setState({ online: true })
    await useOfflineStore.getState().flush('u1')
    expect(useOfflineStore.getState().queue[0].state).toBe('pending')
    expect(useOfflineStore.getState().lastError).toMatch(/Cannot reach/)
  })

  it("never sends another user's queued ops", async () => {
    const { useOfflineStore } = await import('../offline/sync')
    useOfflineStore.setState({ online: false, queue: [], syncing: false })
    await useOfflineStore.getState().queueOp('u1', 'mission_note', { mission_id: 'm1', text: 'mine' })
    syncOps.mockResolvedValue({ results: [] })
    useOfflineStore.setState({ online: true })
    await useOfflineStore.getState().flush('u2')
    expect(syncOps).not.toHaveBeenCalled()
  })
})

describe('notification store', () => {
  const n = (id: string, created: string): AppNotification => ({ id, category: 'geofence', severity: 'warning', title: id, body: '', drone_id: null, mission_id: null, source: 'system', details: {}, created_at: created, personal: false, read: false, archived: false })

  it('live notifications toast once, count unread, and dedupe by id', async () => {
    const { useNotificationStore } = await import('../store/useNotificationStore')
    useNotificationStore.getState().reset()
    const s = useNotificationStore.getState()
    s.receive({ ...n('a', '2026-12-15T10:00:00Z') }, true)
    s.receive({ ...n('a', '2026-12-15T10:00:00Z') }, true) // duplicate (WS + catch-up)
    s.receive({ ...n('b', '2026-12-15T10:00:01Z') }, false) // catch-up backlog: no toast
    const st = useNotificationStore.getState()
    expect(st.items.map((i) => i.id)).toEqual(['b', 'a'])
    expect(st.unread).toBe(2)
    expect(st.toasts.map((t) => t.id)).toEqual(['a'])
    expect(st.newest).toBe('2026-12-15T10:00:01Z')
  })

  it('caps visible toasts', async () => {
    const { useNotificationStore } = await import('../store/useNotificationStore')
    useNotificationStore.getState().reset()
    for (let i = 0; i < 9; i++) useNotificationStore.getState().receive({ ...n(`t${i}`, `2026-12-15T10:00:0${i}Z`) }, true)
    expect(useNotificationStore.getState().toasts.length).toBeLessThanOrEqual(4)
  })
})
