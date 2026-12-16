import { useEffect, useState, type ReactNode } from 'react'
import { TopNavBar } from './TopNavBar'
import { SidebarNav } from './SidebarNav'
import { PageTitleBar } from './PageTitleBar'
import { ToastHost } from '../notifications/ToastHost'
import { wireNotifications } from '../../store/useNotificationStore'
import { useOfflineStore, wireConnectivity } from '../../offline/sync'
import { useAuthStore } from '../../store/useAuthStore'
import { useDroneStore } from '../../store/useDroneStore'

interface AppShellProps {
  title: string
  actions?: ReactNode
  children: ReactNode
  /** Map/telemetry views render full-bleed content beneath the title bar with no outer padding. */
  fullBleed?: boolean
}

export function AppShell({ title, actions, children, fullBleed = false }: AppShellProps) {
  const [sidebarOpen, setSidebarOpen] = useState(false)
  const userId = useAuthStore((s) => s.user?.id ?? null)

  useEffect(() => {
    wireNotifications()
    wireConnectivity(() => useAuthStore.getState().user?.id ?? null)
  }, [])

  useEffect(() => {
    if (!userId) return
    // One realtime socket for every signed-in page: notifications must reach the user
    // wherever they are (idempotent; telemetry is coalesced per animation frame).
    useDroneStore.getState().connectTelemetry()
    const off = useOfflineStore.getState()
    void off.refresh(userId)
    if (off.online) {
      void off.flush(userId)
      void off.cacheSnapshot()
    }
  }, [userId])

  return (
    <div className="app-shell" style={{ height: '100vh', background: 'var(--dm-charcoal-950)', display: 'flex', flexDirection: 'column', overflow: 'hidden' }}>
      <TopNavBar onToggleSidebar={() => setSidebarOpen(true)} />
      <SidebarNav open={sidebarOpen} onClose={() => setSidebarOpen(false)} />
      <PageTitleBar title={title} actions={actions} />
      <main style={{ flex: '1 1 auto', padding: fullBleed ? 0 : 'var(--dm-space-lg)', minHeight: 0, display: 'flex', flexDirection: 'column', overflow: fullBleed ? 'hidden' : 'auto' }}>
        {children}
      </main>
      <ToastHost />
    </div>
  )
}
