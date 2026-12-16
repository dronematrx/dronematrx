import type { ReactNode } from 'react'
import { AppShell } from '../layout/AppShell'
import { RequirePermission } from '../auth/RequirePermission'
import type { Permission } from '../../lib/permissions'
import { SettingsTabs } from './SettingsTabs'

export function SettingsFrame({ need, children }: { need: Permission; children: ReactNode }) {
  return (
    <AppShell title="Settings" actions={<SettingsTabs />}>
      <RequirePermission need={need}>
        <div style={{ color: 'var(--dm-text-on-dark)', display: 'grid', gap: '1rem', maxWidth: 1200 }}>{children}</div>
      </RequirePermission>
    </AppShell>
  )
}

export function Msg({ text, error }: { text: string | null; error?: boolean }) {
  if (!text) return null
  return <p role={error ? 'alert' : 'status'} className={error ? 'dm-error' : undefined} style={{ margin: 0, fontSize: '.85rem' }}>{text}</p>
}
