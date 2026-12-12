import { useEffect, useState } from 'react'
import { ShieldAlert, X } from 'lucide-react'
import { SAFETY_KINDS, recentSafetyEvents, type SafetyEvent } from '../../api/safety'
import { realtimeEvents } from '../../telemetry/realtimeEvents'

const RECENT_MS = 5 * 60_000
const BG: Record<string, string> = { critical: '#7f1d1d', warning: '#78350f', info: '#1e3a5f' }

/** Live safety-monitor alerts (geofence breach / RTH / link loss / low battery). */
export function SafetyAlerts({ names }: { names: Record<string, string> }) {
  const [alerts, setAlerts] = useState<SafetyEvent[]>([])
  const [dismissed, setDismissed] = useState<Set<string>>(new Set())

  useEffect(() => {
    recentSafetyEvents(20)
      .then((evs) => setAlerts(evs.filter((e) => SAFETY_KINDS.has(e.kind) && Date.now() - Date.parse(e.occurred_at) < RECENT_MS)))
      .catch(() => undefined)
    const on = (e: Event) => {
      const ev = (e as CustomEvent<SafetyEvent>).detail
      if (!ev?.id) return
      setAlerts((xs) => [ev, ...xs.filter((x) => x.id !== ev.id)].slice(0, 30))
    }
    realtimeEvents.addEventListener('safety_alert', on)
    return () => realtimeEvents.removeEventListener('safety_alert', on)
  }, [])

  // newest state per drone: a cleared breach hides the earlier breach banner
  const latest = new Map<string, SafetyEvent>()
  for (const a of alerts) {
    const k = a.drone_id ?? a.id
    if (!latest.has(k)) latest.set(k, a)
  }
  const shown = [...latest.values()].filter((a) => !dismissed.has(a.id) && a.severity !== 'info').slice(0, 4)
  if (!shown.length) return null
  return (
    <div role="alert" aria-live="assertive" data-testid="safety-alerts" style={{ position: 'absolute', top: 8, left: 8, right: 120, zIndex: 1100, display: 'grid', gap: 4 }}>
      {shown.map((a) => (
        <div key={a.id} style={{ background: BG[a.severity], border: '1px solid #ef4444aa', borderRadius: 6, padding: '.35rem .55rem', display: 'flex', gap: 8, alignItems: 'center', fontSize: '.75rem', boxShadow: '0 2px 8px #0008' }}>
          <ShieldAlert size={14} />
          <span className="dm-mono" style={{ opacity: 0.8 }}>{new Date(a.occurred_at).toLocaleTimeString()}</span>
          <span style={{ textTransform: 'uppercase', fontSize: '.65rem', padding: '0 4px', border: '1px solid currentColor', borderRadius: 3 }}>{a.source}</span>
          <span style={{ flex: 1 }}>
            {a.drone_id && !a.message.startsWith(names[a.drone_id] ?? '\u0000') && <strong>{names[a.drone_id] ?? 'Drone'}: </strong>}
            {a.message}
          </span>
          {a.response_status && <span className="dm-mono" style={{ opacity: 0.85 }}>{a.response_status}</span>}
          <button type="button" aria-label="Dismiss alert" onClick={() => setDismissed((s) => new Set(s).add(a.id))} style={{ background: 'none', border: 0, color: 'inherit', cursor: 'pointer' }}>
            <X size={13} />
          </button>
        </div>
      ))}
    </div>
  )
}
