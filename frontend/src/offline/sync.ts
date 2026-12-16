/** Store-and-forward sync (Sprint 10.4). Changes made offline are queued in IndexedDB with
 * a client operation id; on reconnection they are sent in order. The server applies each
 * op at most once (idempotent by id), re-checks the user's permission, and reports
 * applied / conflict / rejected. Conflicts are kept for the user to resolve; they are
 * never silently overwritten. */
import { create } from 'zustand'
import * as offlineApi from '../api/offline'
import type { OpKind } from '../api/offline'
import { enqueue, listOps, removeOp, saveSnapshot, type QueuedOp } from './db'

export function newOpId(): string {
  if (typeof crypto !== 'undefined' && 'randomUUID' in crypto) return crypto.randomUUID()
  return `op-${Date.now()}-${Math.random().toString(36).slice(2, 12)}`
}

interface SyncState {
  online: boolean
  queue: QueuedOp[]
  syncing: boolean
  lastSyncAt: string | null
  lastError: string | null
  refresh: (owner: string) => Promise<void>
  queueOp: (owner: string, kind: OpKind, payload: Record<string, unknown>) => Promise<QueuedOp>
  flush: (owner: string) => Promise<{ applied: number; conflict: number; rejected: number }>
  discard: (owner: string, id: string) => Promise<void>
  cacheSnapshot: () => Promise<void>
}

export const useOfflineStore = create<SyncState>((set, get) => ({
  online: typeof navigator === 'undefined' ? true : navigator.onLine,
  queue: [],
  syncing: false,
  lastSyncAt: null,
  lastError: null,

  refresh: async (owner) => {
    set({ queue: await listOps(owner).catch(() => []) })
  },

  queueOp: async (owner, kind, payload) => {
    const op: QueuedOp = { client_op_id: newOpId(), kind, payload, occurred_at: new Date().toISOString(), state: 'pending', attempts: 0, owner }
    await enqueue(op)
    await get().refresh(owner)
    if (get().online) void get().flush(owner)
    return op
  },

  flush: async (owner) => {
    const counts = { applied: 0, conflict: 0, rejected: 0 }
    if (get().syncing) return counts
    const pending = (await listOps(owner)).filter((o) => o.state === 'pending')
    if (!pending.length) return counts
    set({ syncing: true, lastError: null })
    try {
      for (let i = 0; i < pending.length; i += 100) {
        const batch = pending.slice(i, i + 100)
        const { results } = await offlineApi.syncOps(batch.map(({ client_op_id, kind, occurred_at, payload }) => ({ client_op_id, kind, occurred_at, payload })))
        for (const r of results) {
          const op = batch.find((o) => o.client_op_id === r.client_op_id)
          if (!op) continue
          counts[r.status] += 1
          if (r.status === 'applied') await removeOp(op.client_op_id)
          else await enqueue({ ...op, state: r.status, result: r.result, attempts: op.attempts + 1 })
        }
      }
      set({ lastSyncAt: new Date().toISOString() })
    } catch (err) {
      // Network still down or server error: ops stay pending and are retried later.
      set({ lastError: err instanceof Error ? err.message : 'Sync failed' })
    } finally {
      set({ syncing: false })
      await get().refresh(owner)
    }
    return counts
  },

  discard: async (owner, id) => {
    await removeOp(id)
    await get().refresh(owner)
  },

  cacheSnapshot: async () => {
    try {
      const snap = await offlineApi.getSnapshot()
      await saveSnapshot(snap.missions, snap.generated_at)
    } catch {
      // offline or not permitted: keep the previous snapshot
    }
  },
}))

let wired = false
/** Called once by the app shell with the signed-in user's id. */
export function wireConnectivity(getOwner: () => string | null): void {
  if (wired || typeof window === 'undefined') return
  wired = true
  const update = () => {
    const online = navigator.onLine
    useOfflineStore.setState({ online })
    const owner = getOwner()
    if (online && owner) void useOfflineStore.getState().flush(owner)
  }
  window.addEventListener('online', update)
  window.addEventListener('offline', update)
}
