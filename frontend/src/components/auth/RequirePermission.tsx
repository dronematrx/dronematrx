import { ShieldAlert } from 'lucide-react'
import { Link } from 'react-router-dom'
import { useAuthStore } from '../../store/useAuthStore'
import { hasPermission, type Permission } from '../../lib/permissions'

export function AccessDenied({ need }: { need: Permission }) {
  const role = useAuthStore((s) => s.user?.role)
  return (
    <div role="alert" data-testid="access-denied" style={{ display: 'grid', placeItems: 'center', padding: '4rem 1rem', color: 'var(--dm-text-on-dark)', textAlign: 'center', gap: '.75rem' }}>
      <ShieldAlert size={40} aria-hidden />
      <h2 style={{ margin: 0 }}>Access denied</h2>
      <p style={{ margin: 0, opacity: 0.8 }}>
        Your role ({role ?? 'unknown'}) does not include <code>{need}</code>. Ask an administrator if you need it.
      </p>
      <Link className="dm-btn" to="/mission-control">Back to Mission Control</Link>
    </div>
  )
}

/** Route/section guard. Renders nothing restricted (no data is fetched) unless allowed. */
export function RequirePermission({ need, children }: { need: Permission; children: React.ReactNode }) {
  const perms = useAuthStore((s) => s.user?.permissions)
  if (!hasPermission(perms, need)) return <AccessDenied need={need} />
  return <>{children}</>
}
