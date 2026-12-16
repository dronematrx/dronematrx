/** Notifications (Sprint 9.4). One source of truth:
 *  - real time: `{"type":"notification"}` frames on the existing telemetry WebSocket
 *    (via realtimeEvents; no second socket, no polling while connected)
 *  - catch-up: after (re)connecting, GET /notifications?after=<newest seen>
 *  - persistence and read state live on the server; this store is a view of it. */
import { create } from 'zustand'
import * as sysApi from '../api/system'
import type { AppNotification } from '../api/system'
import { realtimeEvents } from '../telemetry/realtimeEvents'

export interface Toast { id: string; n: AppNotification; shownAt: number; latencyMs: number | null }

interface NotificationState {
  items: AppNotification[]
  unread: number
  toasts: Toast[]
  loaded: boolean
  newest: string | null
  load: () => Promise<void>
  catchUp: () => Promise<void>
  receive: (n: AppNotification, live: boolean) => void
  dismissToast: (id: string) => void
  markRead: (ids: string[], read?: boolean) => Promise<void>
  markAllRead: () => Promise<void>
  archive: (ids: string[]) => Promise<void>
  reset: () => void
}

const MAX_TOASTS = 4
/** Timing log read by the E2E suite (toast latency); kept tiny. */
export const toastTimings: { id: string; mission_id: string | null; created_at: string | null; shownAt: number }[] = []

export const useNotificationStore = create<NotificationState>((set, get) => ({
  items: [],
  unread: 0,
  toasts: [],
  loaded: false,
  newest: null,

  load: async () => {
    const res = await sysApi.listNotifications({ page_size: 50 })
    set({ items: res.items, unread: res.unread, loaded: true, newest: res.items[0]?.created_at ?? get().newest })
  },

  catchUp: async () => {
    const after = get().newest
    if (!after) return get().load()
    const res = await sysApi.listNotifications({ after, page_size: 100 })
    // oldest first so toasts appear in order; at most a few toasts for a backlog
    const fresh = res.items.filter((n) => !get().items.some((x) => x.id === n.id)).reverse()
    fresh.forEach((n, i) => get().receive(n, i >= fresh.length - 2))
    set({ unread: res.unread })
  },

  receive: (n, live) => {
    if (get().items.some((x) => x.id === n.id)) return
    const shownAt = performance.now()
    const created = n.created_at ? Date.parse(n.created_at) : NaN
    const latencyMs = Number.isFinite(created) ? Math.max(0, Date.now() - created) : null
    set((s) => ({
      items: [n, ...s.items].slice(0, 200),
      unread: s.unread + (n.read ? 0 : 1),
      newest: n.created_at && (!s.newest || n.created_at > s.newest) ? n.created_at : s.newest,
      toasts: live ? [...s.toasts, { id: n.id, n, shownAt, latencyMs }].slice(-MAX_TOASTS) : s.toasts,
    }))
    if (live) {
      toastTimings.push({ id: n.id, mission_id: n.mission_id, created_at: n.created_at, shownAt: Date.now() })
      if (toastTimings.length > 50) toastTimings.shift()
    }
  },

  dismissToast: (id) => set((s) => ({ toasts: s.toasts.filter((t) => t.id !== id) })),

  markRead: async (ids, read = true) => {
    const res = await sysApi.markRead(ids, read)
    set((s) => ({ unread: res.unread, items: s.items.map((n) => (ids.includes(n.id) ? { ...n, read } : n)) }))
  },

  markAllRead: async () => {
    await sysApi.markAllRead()
    set((s) => ({ unread: 0, items: s.items.map((n) => ({ ...n, read: true })) }))
  },

  archive: async (ids) => {
    const res = await sysApi.archiveNotifications(ids)
    set((s) => ({ unread: res.unread, items: s.items.filter((n) => !ids.includes(n.id)) }))
  },

  reset: () => set({ items: [], unread: 0, toasts: [], loaded: false, newest: null }),
}))

let wired = false
export function wireNotifications(): void {
  if (wired) return
  wired = true
  realtimeEvents.addEventListener('notification', (e) => {
    const n = (e as CustomEvent<AppNotification>).detail
    if (n && n.id) useNotificationStore.getState().receive(n, true)
  })
  realtimeEvents.addEventListener('connection', (e) => {
    if ((e as CustomEvent<boolean>).detail) void useNotificationStore.getState().catchUp().catch(() => undefined)
  })
  if (typeof window !== 'undefined') (window as unknown as { __dmToastTimings: typeof toastTimings }).__dmToastTimings = toastTimings
}
