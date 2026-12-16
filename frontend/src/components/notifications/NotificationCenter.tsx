import { useEffect, useMemo, useState } from 'react'
import { Archive, Bell, CheckCheck, X } from 'lucide-react'
import { useNavigate } from 'react-router-dom'
import { useNotificationStore } from '../../store/useNotificationStore'
import { CATEGORY_LABEL, SEVERITY_COLOR, relTime } from './severity'

export function NotificationBell() {
  const unread = useNotificationStore((s) => s.unread)
  const load = useNotificationStore((s) => s.load)
  const loaded = useNotificationStore((s) => s.loaded)
  const [open, setOpen] = useState(false)
  useEffect(() => {
    if (!loaded) void load().catch(() => undefined)
  }, [loaded, load])
  return (
    <>
      <button
        type="button"
        aria-label={`Notifications, ${unread} unread`}
        data-testid="notification-bell"
        onClick={() => setOpen((v) => !v)}
        style={{ position: 'relative', background: 'transparent', border: 0, color: 'inherit', display: 'grid', placeItems: 'center' }}
      >
        <Bell size={20} />
        {unread > 0 && (
          <span data-testid="unread-count" aria-hidden="true" style={{ position: 'absolute', top: -6, right: -8, minWidth: 18, height: 18, borderRadius: 9, background: 'var(--dm-status-alert, #e5484d)', color: '#fff', fontSize: '.65rem', display: 'grid', placeItems: 'center', padding: '0 4px', fontWeight: 700 }}>
            {unread > 99 ? '99+' : unread}
          </span>
        )}
      </button>
      {open && <NotificationCenter onClose={() => setOpen(false)} />}
    </>
  )
}

export function NotificationCenter({ onClose }: { onClose: () => void }) {
  const { items, unread, markRead, markAllRead, archive } = useNotificationStore()
  const navigate = useNavigate()
  const [category, setCategory] = useState('')
  const [unreadOnly, setUnreadOnly] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const shown = useMemo(() => items.filter((n) => (!category || n.category === category) && (!unreadOnly || !n.read)), [items, category, unreadOnly])
  const categories = useMemo(() => Array.from(new Set(items.map((n) => n.category))).sort(), [items])
  const act = (p: Promise<unknown>) => p.then(() => setError(null)).catch((e) => setError(e instanceof Error ? e.message : 'Failed'))

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  return (
    <section
      role="dialog"
      aria-label="Notification center"
      data-testid="notification-center"
      style={{ position: 'absolute', right: 'var(--dm-space-lg)', top: '100%', width: 'min(28rem, 94vw)', maxHeight: '70vh', display: 'flex', flexDirection: 'column', background: 'var(--dm-navy-900)', color: 'var(--dm-text-on-dark)', boxShadow: '0 .75rem 1.5rem rgb(0 0 0 / .45)', zIndex: 50, textTransform: 'none', letterSpacing: 0 }}
    >
      <header style={{ display: 'flex', alignItems: 'center', gap: '.5rem', padding: '.75rem', borderBottom: '1px solid rgb(255 255 255 / .1)' }}>
        <strong>Notifications</strong>
        <span className="dm-mono" style={{ fontSize: '.75rem', opacity: 0.7 }}>{unread} unread</span>
        <button type="button" className="dm-btn" style={{ marginLeft: 'auto', fontSize: '.72rem' }} onClick={() => act(markAllRead())} data-testid="mark-all-read">
          <CheckCheck size={14} /> Mark all read
        </button>
        <button type="button" aria-label="Close notifications" onClick={onClose} style={{ background: 'transparent', border: 0, color: 'inherit' }}>
          <X size={16} />
        </button>
      </header>
      <div style={{ display: 'flex', gap: '.5rem', padding: '.5rem .75rem', alignItems: 'center', fontSize: '.8rem' }}>
        <select className="dm-input" aria-label="Filter by category" value={category} onChange={(e) => setCategory(e.target.value)}>
          <option value="">All categories</option>
          {categories.map((c) => <option key={c} value={c}>{CATEGORY_LABEL[c] ?? c}</option>)}
        </select>
        <label style={{ display: 'flex', gap: '.3rem', alignItems: 'center' }}>
          <input type="checkbox" checked={unreadOnly} onChange={(e) => setUnreadOnly(e.target.checked)} /> Unread only
        </label>
      </div>
      {error && <p className="dm-error" style={{ margin: '0 .75rem' }}>{error}</p>}
      <ul style={{ listStyle: 'none', margin: 0, padding: 0, overflowY: 'auto' }}>
        {shown.length === 0 && <li style={{ padding: '1.5rem', opacity: 0.7, textAlign: 'center' }}>No notifications</li>}
        {shown.map((n) => (
          <li key={n.id} data-testid="notification-item" data-read={n.read} style={{ display: 'grid', gridTemplateColumns: '4px 1fr auto', gap: '.6rem', padding: '.6rem .75rem', borderBottom: '1px solid rgb(255 255 255 / .06)', background: n.read ? 'transparent' : 'rgb(255 255 255 / .04)' }}>
            <span style={{ background: SEVERITY_COLOR[n.severity] ?? SEVERITY_COLOR.info, borderRadius: 2 }} aria-hidden />
            <div style={{ display: 'grid', gap: '.15rem', minWidth: 0 }}>
              <span style={{ fontSize: '.68rem', opacity: 0.7, textTransform: 'uppercase', letterSpacing: '.06em' }}>
                {CATEGORY_LABEL[n.category] ?? n.category} · {n.severity} · {relTime(n.created_at)}
              </span>
              <strong style={{ fontSize: '.85rem', fontWeight: n.read ? 500 : 700 }}>{n.title}</strong>
              {n.body && <span style={{ fontSize: '.78rem', opacity: 0.85 }}>{n.body}</span>}
              {n.mission_id && (
                <button type="button" onClick={() => { void act(markRead([n.id])); onClose(); navigate(`/missions/${n.mission_id}/replay`) }} style={{ justifySelf: 'start', background: 'transparent', border: 0, color: 'var(--dm-status-info, #3e9cff)', padding: 0, fontSize: '.75rem', textDecoration: 'underline' }}>
                  Open mission
                </button>
              )}
            </div>
            <div style={{ display: 'grid', gap: '.25rem', alignContent: 'start' }}>
              <button type="button" className="dm-btn" style={{ fontSize: '.68rem' }} onClick={() => act(markRead([n.id], !n.read))}>
                {n.read ? 'Unread' : 'Read'}
              </button>
              <button type="button" className="dm-btn" aria-label="Archive" style={{ fontSize: '.68rem' }} onClick={() => act(archive([n.id]))}>
                <Archive size={12} />
              </button>
            </div>
          </li>
        ))}
      </ul>
    </section>
  )
}
