import { useEffect, useState } from 'react'
import { CloudOff, RefreshCw, StickyNote } from 'lucide-react'
import { useNavigate } from 'react-router-dom'
import type { SnapshotMission } from '../../api/offline'
import { loadSnapshot } from '../../offline/db'
import { useOfflineStore } from '../../offline/sync'
import { useAuthStore } from '../../store/useAuthStore'
import { useCan } from '../../lib/permissions'

const EDITABLE = ['draft', 'planning']

interface MissionLike { id: string; name: string; status: string; updated_at?: string | null; description?: string | null }

/** Field notes and small edits that work with or without a connection: they are queued
 * locally and sent when the server is reachable. Conflicts are shown, never overwritten. */
export function OfflinePanel({ mission }: { mission: MissionLike | null }) {
  const userId = useAuthStore((s) => s.user?.id ?? '')
  const canSync = useCan('offline.sync')
  const { online, queue, syncing, lastSyncAt, lastError, queueOp, flush, discard } = useOfflineStore()
  const [note, setNote] = useState('')
  const [name, setName] = useState(mission?.name ?? '')
  const [msg, setMsg] = useState<string | null>(null)
  if (!canSync) return null
  const pending = queue.filter((o) => o.state === 'pending')
  const problems = queue.filter((o) => o.state !== 'pending')

  return (
    <section className="dm-card" data-testid="offline-panel" style={{ background: 'var(--dm-navy-900)', display: 'grid', gap: '.5rem' }}>
      <div style={{ display: 'flex', gap: '.4rem', alignItems: 'center' }}>
        <div className="dm-card-title" style={{ margin: 0 }}>Field notes {online ? '' : '· offline'}</div>
        {!online && <CloudOff size={14} aria-label="offline" />}
        <span style={{ marginLeft: 'auto', fontSize: '.7rem', opacity: 0.8 }} data-testid="offline-queue-count">{pending.length} queued</span>
        <button type="button" className="dm-btn" disabled={!online || syncing || !pending.length} onClick={() => flush(userId).then((c) => setMsg(`Sync: ${c.applied} applied, ${c.conflict} conflict, ${c.rejected} rejected`))} aria-label="Sync now" data-testid="offline-sync-now">
          <RefreshCw size={13} />
        </button>
      </div>
      {mission ? (
        <>
          <label className="dm-field">
            <span>Note for “{mission.name}”</span>
            <textarea className="dm-input" rows={2} maxLength={2000} value={note} onChange={(e) => setNote(e.target.value)} data-testid="offline-note" />
          </label>
          <button type="button" className="dm-btn" disabled={!note.trim()} data-testid="offline-note-add" onClick={async () => {
            await queueOp(userId, 'mission_note', { mission_id: mission.id, text: note.trim() })
            setNote('')
            setMsg(online ? 'Note sent' : 'Note saved on this device; it will be sent when you reconnect')
          }}>
            <StickyNote size={13} /> Add note
          </button>
          {EDITABLE.includes(mission.status) && (
            <div style={{ display: 'flex', gap: 4, alignItems: 'end' }}>
              <label className="dm-field" style={{ flex: 1 }}><span>Rename</span><input className="dm-input" value={name} maxLength={255} onChange={(e) => setName(e.target.value)} data-testid="offline-rename" /></label>
              <button type="button" className="dm-btn" disabled={!name.trim() || name === mission.name} data-testid="offline-rename-save" onClick={async () => {
                await queueOp(userId, 'mission_update', { mission_id: mission.id, base_updated_at: mission.updated_at ?? null, changes: { name: name.trim() } })
                setMsg(online ? 'Rename sent' : 'Rename queued')
              }}>Save</button>
            </div>
          )}
        </>
      ) : (
        <p style={{ margin: 0, fontSize: '.8rem', opacity: 0.7 }}>Select a mission to add a note.</p>
      )}
      {msg && <p role="status" style={{ margin: 0, fontSize: '.75rem' }}>{msg}</p>}
      {lastError && <p className="dm-error" style={{ margin: 0, fontSize: '.75rem' }}>Last sync attempt: {lastError}</p>}
      {lastSyncAt && <p style={{ margin: 0, fontSize: '.7rem', opacity: 0.7 }}>Last sync {new Date(lastSyncAt).toLocaleTimeString()}</p>}
      {problems.map((o) => {
        const server = (o.result?.server ?? null) as { name?: string; updated_at?: string; status?: string } | null
        return (
          <div key={o.client_op_id} data-testid={`offline-${o.state}`} style={{ border: '1px solid #eb6263', borderRadius: 6, padding: '.4rem .5rem', fontSize: '.75rem', display: 'grid', gap: '.3rem' }}>
            <strong>{o.state === 'conflict' ? 'Conflict' : 'Rejected'} · {o.kind.replace('_', ' ')}</strong>
            <span>{String(o.result?.reason ?? o.result?.error ?? '')}</span>
            {server && <span>Server now: “{server.name}” ({server.status})</span>}
            <span style={{ display: 'flex', gap: 4 }}>
              {o.state === 'conflict' && server?.updated_at && server.status && EDITABLE.includes(server.status) && (
                <button type="button" className="dm-btn" data-testid="offline-keep-mine" onClick={async () => {
                  await discard(userId, o.client_op_id)
                  await queueOp(userId, o.kind, { ...o.payload, base_updated_at: server.updated_at })
                }}>Keep mine</button>
              )}
              <button type="button" className="dm-btn" data-testid="offline-discard" onClick={() => discard(userId, o.client_op_id)}>{o.state === 'conflict' ? 'Keep server version' : 'Dismiss'}</button>
            </span>
          </div>
        )
      })}
    </section>
  )
}

/** When the mission list cannot be loaded (offline), show the last snapshot. */
export function OfflineMissionList({ onPick }: { onPick: (m: SnapshotMission) => void }) {
  const [snap, setSnap] = useState<{ missions: SnapshotMission[]; saved_at: string } | null>(null)
  const navigate = useNavigate()
  useEffect(() => {
    loadSnapshot().then(setSnap).catch(() => setSnap(null))
  }, [])
  if (!snap) return null
  return (
    <div data-testid="offline-mission-list" style={{ display: 'grid', gap: '.4rem' }}>
      <p style={{ margin: 0, fontSize: '.8rem', opacity: 0.85 }}>Showing missions saved on this device at {new Date(snap.saved_at).toLocaleString()} (read only until you reconnect).</p>
      <table className="dm-mission-table">
        <thead><tr><th>Mission</th><th>Status</th><th>Updated</th></tr></thead>
        <tbody>
          {snap.missions.map((m) => (
            <tr key={m.id} onClick={() => onPick(m)} onDoubleClick={() => navigate(`/missions/${m.id}/replay`)} style={{ cursor: 'pointer' }} data-testid="offline-mission-row">
              <td style={{ fontWeight: 600 }}>{m.name}</td><td>{m.status}</td><td className="dm-mono">{m.updated_at ? new Date(m.updated_at).toLocaleString() : ''}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
