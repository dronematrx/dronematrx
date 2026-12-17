import { Link, useSearchParams } from 'react-router-dom'
import { useAuthStore } from '../../store/useAuthStore'
import { hasPermission, type Permission } from '../../lib/permissions'

const SETTINGS_TABS: { key: string; label: string; need: Permission }[] = [
  { key: 'organization', label: 'Organization', need: 'organization.view' },
  { key: 'users', label: 'Users & Roles', need: 'users.view' },
  { key: 'geofences', label: 'Geofences', need: 'geofences.view' },
  { key: 'plugins', label: 'Plugins', need: 'plugins.view' },
  { key: 'models', label: 'Plugins › Models', need: 'plugins.view' },
  { key: 'recovery', label: 'Safe Landing & Recovery', need: 'geofences.view' },
  { key: 'health', label: 'System Health', need: 'system.view' },
  { key: 'api-keys', label: 'API Keys', need: 'api_keys.manage' },
  { key: 'audit', label: 'Audit Log', need: 'audit.view' },
]

export function SettingsTabs() {
  const [params] = useSearchParams()
  const perms = useAuthStore((s) => s.user?.permissions)
  const tab = params.get('tab') ?? 'organization'
  const tabs = perms ? SETTINGS_TABS.filter((t) => hasPermission(perms, t.need)) : SETTINGS_TABS
  return (
    <nav aria-label="Settings sections" style={{ display: 'flex', gap: 4, flexWrap: 'wrap' }}>
      {tabs.map((t) => (
        <Link key={t.key} to={`/settings?tab=${t.key}`} className={`dm-btn ${tab === t.key ? 'dm-btn--primary' : ''}`} aria-current={tab === t.key ? 'page' : undefined} data-testid={`settings-tab-${t.key}`}>
          {t.label}
        </Link>
      ))}
    </nav>
  )
}
