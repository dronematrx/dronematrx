import { Link, useSearchParams } from 'react-router-dom'

const TABS = [
  { key: 'geofences', label: 'Geofences' },
  { key: 'models', label: 'Plugins › Model Management' },
  { key: 'recovery', label: 'Safe Landing & Recovery' },
]

export function SettingsTabs() {
  const [params] = useSearchParams()
  const tab = params.get('tab') ?? 'geofences'
  return (
    <nav aria-label="Settings sections" style={{ display: 'flex', gap: 4 }}>
      {TABS.map((t) => (
        <Link key={t.key} to={`/settings?tab=${t.key}`} className={`dm-btn ${tab === t.key ? 'dm-btn--primary' : ''}`} aria-current={tab === t.key ? 'page' : undefined} data-testid={`settings-tab-${t.key}`}>
          {t.label}
        </Link>
      ))}
    </nav>
  )
}
