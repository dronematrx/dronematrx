import { useCallback, useEffect, useState } from 'react'
import { RefreshCw } from 'lucide-react'
import * as sysApi from '../../api/system'
import type { SystemHealth } from '../../api/system'
import { Msg, SettingsFrame } from './SettingsFrame'
import { errText } from '../../lib/errText'

const COLOR: Record<string, string> = { ok: '#53c556', degraded: '#fbb315', down: '#eb6263', disabled: '#9C9FAB', not_used: '#9C9FAB', unknown: '#9C9FAB' }
const ICON: Record<string, string> = { ok: '✓', degraded: '!', down: '✕', disabled: '–', not_used: '–', unknown: '?' }

export function HealthSettings() {
  const [h, setH] = useState<SystemHealth | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const load = useCallback(async (refresh: boolean) => {
    setBusy(true)
    try {
      setH(await sysApi.getHealth(refresh))
      setError(null)
    } catch (e) {
      setError(errText(e))
    } finally {
      setBusy(false)
    }
  }, [])
  useEffect(() => {
    sysApi.getHealth(true).then(setH).catch((e) => setError(errText(e)))
    const t = window.setInterval(() => void load(false), 15_000)
    return () => window.clearInterval(t)
  }, [load])
  return (
    <SettingsFrame need="system.view">
      <div style={{ display: 'flex', gap: '.75rem', alignItems: 'center' }}>
        {h && (
          <strong data-testid="health-overall" style={{ color: COLOR[h.overall] }}>
            {ICON[h.overall]} Overall: {h.overall.toUpperCase()}
          </strong>
        )}
        {h && <span style={{ fontSize: '.75rem', opacity: 0.75 }}>checked {new Date(h.checked_at).toLocaleTimeString()} in {h.duration_ms} ms · auto-refresh 15 s</span>}
        <button type="button" className="dm-btn" style={{ marginLeft: 'auto' }} disabled={busy} onClick={() => void load(true)} data-testid="health-refresh"><RefreshCw size={14} /> Check now</button>
      </div>
      <Msg text={error} error />
      <table className="dm-data-table" data-testid="health-table">
        <thead><tr><th>Component</th><th>Status</th><th>Message</th><th>Latency</th><th>Last success</th></tr></thead>
        <tbody>
          {h?.components.map((c) => (
            <tr key={c.name} data-testid={`health-${c.name}`} data-status={c.status}>
              <td>{c.label}</td>
              <td style={{ color: COLOR[c.status] ?? COLOR.unknown, fontWeight: 700, whiteSpace: 'nowrap' }}>{ICON[c.status] ?? '?'} {c.status.replace('_', ' ')}</td>
              <td style={{ fontSize: '.8rem' }}>{c.message}</td>
              <td className="dm-mono">{c.latency_ms != null ? `${c.latency_ms} ms` : '—'}</td>
              <td className="dm-mono">{c.last_success_at ? new Date(c.last_success_at).toLocaleString() : '—'}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p style={{ margin: 0, fontSize: '.75rem', opacity: 0.75 }}>
        “UAV link” distinguishes real aircraft from simulated ones. A healthy simulator is not evidence of a healthy aircraft link.
      </p>
    </SettingsFrame>
  )
}
