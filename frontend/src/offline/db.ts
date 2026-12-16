/** Offline storage (Sprint 10.4) on IndexedDB, no library.
 *
 * Stores
 *  - kv:  small records (last signed-in user profile, mission snapshot + its time)
 *  - ops: the store-and-forward queue of changes made while offline
 *
 * Security: no tokens or passwords are stored here (tokens stay where tokenStorage keeps
 * them); only data the signed-in role could already read. Everything is wiped on logout.
 */
import type { User } from '../api/types'
import { getAccessToken } from '../lib/tokenStorage'
import type { SnapshotMission, SyncOp, SyncResult } from '../api/offline'

const DB_NAME = 'dronematrx-offline'
const DB_VERSION = 1

export interface QueuedOp extends SyncOp {
  state: 'pending' | 'conflict' | 'rejected'
  result?: SyncResult['result']
  attempts: number
  owner: string // user id: one person's queue is never sent with another's token
}

let dbPromise: Promise<IDBDatabase> | null = null

function available(): boolean {
  return typeof indexedDB !== 'undefined'
}

function open(): Promise<IDBDatabase> {
  if (!available()) return Promise.reject(new Error('IndexedDB unavailable'))
  if (!dbPromise) {
    dbPromise = new Promise((resolve, reject) => {
      const req = indexedDB.open(DB_NAME, DB_VERSION)
      req.onupgradeneeded = () => {
        const db = req.result
        if (!db.objectStoreNames.contains('kv')) db.createObjectStore('kv')
        if (!db.objectStoreNames.contains('ops')) db.createObjectStore('ops', { keyPath: 'client_op_id' })
      }
      req.onsuccess = () => resolve(req.result)
      req.onerror = () => {
        dbPromise = null
        reject(req.error)
      }
    })
  }
  return dbPromise
}

function tx<T>(store: string, mode: IDBTransactionMode, fn: (s: IDBObjectStore) => IDBRequest<T> | void): Promise<T | undefined> {
  return open().then(
    (db) =>
      new Promise<T | undefined>((resolve, reject) => {
        const t = db.transaction(store, mode)
        const req = fn(t.objectStore(store))
        t.oncomplete = () => resolve(req ? (req.result as T) : undefined)
        t.onerror = () => reject(t.error)
        t.onabort = () => reject(t.error)
      }),
  )
}

const kvGet = <T,>(key: string) => tx<T>('kv', 'readonly', (s) => s.get(key) as IDBRequest<T>)
// The signed-in check runs when the transaction is created: logout clears the token before
// it clears this database, so a write still in flight from the old session (profile,
// mission snapshot) is either wiped by that clear or skipped here, never left behind.
const kvSet = (key: string, value: unknown) =>
  tx('kv', 'readwrite', (s) => {
    if (getAccessToken()) s.put(value, key)
  })

/** Minimal profile only: enough to render the shell offline. Permissions are UI hints;
 * the server re-checks every queued change when it is replayed. */
export async function rememberUser(user: User): Promise<void> {
  await kvSet('user', { ...user })
}

export async function lastUser(): Promise<User | null> {
  return ((await kvGet<User>('user')) as User | undefined) ?? null
}

export async function saveSnapshot(missions: SnapshotMission[], generatedAt: string): Promise<void> {
  await kvSet('snapshot', { missions, generated_at: generatedAt, saved_at: new Date().toISOString() })
}

export async function loadSnapshot(): Promise<{ missions: SnapshotMission[]; generated_at: string; saved_at: string } | null> {
  return ((await kvGet('snapshot')) as { missions: SnapshotMission[]; generated_at: string; saved_at: string } | undefined) ?? null
}

export async function enqueue(op: QueuedOp): Promise<void> {
  await tx('ops', 'readwrite', (s) => void s.put(op))
}

export async function listOps(owner?: string): Promise<QueuedOp[]> {
  const all = ((await tx<QueuedOp[]>('ops', 'readonly', (s) => s.getAll() as IDBRequest<QueuedOp[]>)) ?? []) as QueuedOp[]
  return all.filter((o) => !owner || o.owner === owner).sort((a, b) => a.occurred_at.localeCompare(b.occurred_at))
}

export async function removeOp(id: string): Promise<void> {
  await tx('ops', 'readwrite', (s) => void s.delete(id))
}

/** Logout / account switch: nothing of the previous user stays on the device. */
export async function clearOfflineData(): Promise<void> {
  if (!available()) return
  await Promise.all([tx('kv', 'readwrite', (s) => void s.clear()), tx('ops', 'readwrite', (s) => void s.clear())]).catch(() => undefined)
  if ('caches' in globalThis) {
    // API responses are never cached by the service worker; map tiles are public data and kept.
    const keys = await caches.keys()
    await Promise.all(keys.filter((k) => k.startsWith('dm-data-')).map((k) => caches.delete(k)))
  }
}
