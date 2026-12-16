import { ChevronRight, X } from 'lucide-react'
import { useNavigate, useLocation } from 'react-router-dom'

import { useAuthStore } from '../../store/useAuthStore'
import { hasPermission, type Permission } from '../../lib/permissions'

/** Items a role cannot use are hidden (the API refuses them anyway). */
const NAV_ITEMS: { label: string; path: string; need: Permission }[] = [
  { label: 'Auto Mission', path: '/auto-mission', need: 'missions.manage' },
  { label: 'Mission Control', path: '/mission-control', need: 'fleet.view' },
  { label: 'Drone Setup', path: '/drone-setup', need: 'fleet.manage' },
  { label: 'Mission', path: '/missions', need: 'missions.view' },
  { label: 'Flight Plan', path: '/map', need: 'missions.view' },
  { label: 'Analyse', path: '/analytics', need: 'analytics.view' },
  { label: 'Fleet', path: '/fleet', need: 'fleet.view' },
  { label: 'Reports', path: '/reports', need: 'missions.view' },
  { label: 'Settings', path: '/settings', need: 'organization.view' },
]

interface SidebarNavProps {
  open: boolean
  onClose: () => void
}

export function SidebarNav({ open, onClose }: SidebarNavProps) {
  const navigate = useNavigate()
  const location = useLocation()
  const perms = useAuthStore((s) => s.user?.permissions)
  // Older sessions without a permission list fall back to showing everything (server still enforces)
  const items = perms ? NAV_ITEMS.filter((i) => hasPermission(perms, i.need)) : NAV_ITEMS

  return (
    <>
      <aside
        aria-hidden={!open}
        // closed drawer: its links must not take keyboard focus either
        inert={!open}
        style={{
          position: 'fixed',
          zIndex: 40,
          inset: '0 auto 0 0',
          width: 'min(22rem, 82vw)',
          padding: 'var(--dm-space-lg)',
          transform: open ? 'translateX(0)' : 'translateX(-100%)',
          transition: 'transform .25s ease',
          color: 'var(--dm-text-on-dark)',
          background: 'color-mix(in srgb, var(--dm-charcoal-950) 94%, transparent)',
          boxShadow: '.6rem 0 1.5rem rgb(0 0 0 / .3)',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: '2.5rem', textTransform: 'uppercase', letterSpacing: '.1em' }}>
          <span>Drone Matrx</span>
          <button type="button" aria-label="Close navigation" onClick={onClose} style={{ background: 'transparent', border: 0, color: 'inherit' }}>
            <X />
          </button>
        </div>
        <nav aria-label="Primary navigation" style={{ display: 'grid', gap: '.35rem' }}>
          {items.map((item) => {
            const active = location.pathname === item.path
            return (
              <button
                key={item.label}
                type="button"
                onClick={() => {
                  navigate(item.path)
                  onClose()
                }}
                style={{
                  border: 0,
                  color: 'var(--dm-text-on-dark)',
                  background: active ? 'color-mix(in srgb, var(--dm-slate-700) 55%, transparent)' : 'transparent',
                  opacity: active ? 1 : 0.75,
                  letterSpacing: '.07em',
                  textTransform: 'uppercase',
                  padding: '1rem',
                  display: 'flex',
                  alignItems: 'center',
                  gap: '.6rem',
                  textAlign: 'left',
                  fontSize: '1.1rem',
                }}
              >
                <ChevronRight size={18} /> {item.label}
              </button>
            )
          })}
        </nav>
      </aside>
      {open && (
        <button
          type="button"
          aria-label="Dismiss navigation"
          onClick={onClose}
          style={{ position: 'fixed', inset: 0, zIndex: 35, border: 0, background: 'rgb(0 0 0 / .35)' }}
        />
      )}
    </>
  )
}
