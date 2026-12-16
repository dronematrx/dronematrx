import { useEffect } from 'react'
import { X } from 'lucide-react'
import { useNavigate } from 'react-router-dom'
import { useNotificationStore, type Toast } from '../../store/useNotificationStore'
import { CATEGORY_LABEL, SEVERITY_COLOR } from './severity'

function ToastCard({ t }: { t: Toast }) {
  const dismiss = useNotificationStore((s) => s.dismissToast)
  const markRead = useNotificationStore((s) => s.markRead)
  const navigate = useNavigate()
  const critical = t.n.severity === 'critical'
  useEffect(() => {
    if (critical) return // critical toasts stay until acknowledged
    const timer = window.setTimeout(() => dismiss(t.id), 7000)
    return () => window.clearTimeout(timer)
  }, [critical, dismiss, t.id])
  return (
    <div
      role={critical ? 'alert' : 'status'}
      data-testid="toast"
      data-severity={t.n.severity}
      style={{ background: 'var(--dm-navy-900)', color: 'var(--dm-text-on-dark)', borderLeft: `4px solid ${SEVERITY_COLOR[t.n.severity] ?? SEVERITY_COLOR.info}`, borderRadius: 'var(--dm-radius-sm, 6px)', padding: '.7rem .8rem', boxShadow: '0 .6rem 1.4rem rgb(0 0 0 / .4)', width: 'min(24rem, 90vw)', display: 'grid', gap: '.25rem' }}
    >
      <div style={{ display: 'flex', alignItems: 'start', gap: '.5rem' }}>
        <span style={{ fontSize: '.68rem', textTransform: 'uppercase', letterSpacing: '.08em', opacity: 0.75 }}>
          {CATEGORY_LABEL[t.n.category] ?? t.n.category} · {t.n.severity}
          {t.n.source === 'simulation' || t.n.details?.simulated ? ' · SIMULATION' : ''}
        </span>
        <button type="button" aria-label="Dismiss notification" onClick={() => dismiss(t.id)} style={{ marginLeft: 'auto', background: 'transparent', border: 0, color: 'inherit' }}>
          <X size={14} />
        </button>
      </div>
      <strong style={{ fontSize: '.9rem' }}>{t.n.title}</strong>
      {t.n.body && <span style={{ fontSize: '.8rem', opacity: 0.85 }}>{t.n.body}</span>}
      {t.n.mission_id && (
        <button
          type="button"
          className="dm-btn"
          style={{ justifySelf: 'start', fontSize: '.72rem' }}
          onClick={() => {
            void markRead([t.id]).catch(() => undefined)
            dismiss(t.id)
            navigate(`/missions/${t.n.mission_id}/replay`)
          }}
        >
          Open mission
        </button>
      )}
    </div>
  )
}

export function ToastHost() {
  const toasts = useNotificationStore((s) => s.toasts)
  return (
    <div aria-live="polite" style={{ position: 'fixed', right: '1rem', bottom: '1rem', display: 'grid', gap: '.5rem', zIndex: 1000 }}>
      {toasts.map((t) => <ToastCard key={t.id} t={t} />)}
    </div>
  )
}
