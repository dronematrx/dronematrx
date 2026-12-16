import { lazy, Suspense, type ReactNode } from 'react'
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom'
import { RequireAuth } from './components/auth/RequireAuth'
import { LandingPage } from './components/LandingPage'
import { LoginPage } from './pages/LoginPage'

// Route-level code splitting (Sprint 10.3): each page is its own chunk, so the first
// load only fetches the landing/login shell. Named exports are mapped to default.
const page = <K extends string>(load: () => Promise<Record<K, React.ComponentType>>, name: K) =>
  lazy(() => load().then((m) => ({ default: m[name] })))

const FleetPage = page(() => import('./pages/FleetPage'), 'FleetPage')
const MapPage = page(() => import('./pages/MapPage'), 'MapPage')
const AnalyticsPage = page(() => import('./pages/AnalyticsPage'), 'AnalyticsPage')
const MissionsPage = page(() => import('./pages/MissionsPage'), 'MissionsPage')
const MissionControlPage = page(() => import('./pages/MissionControlPage'), 'MissionControlPage')
const MissionWizardPage = page(() => import('./pages/MissionWizardPage'), 'MissionWizardPage')
const SimulationPage = page(() => import('./pages/SimulationPage'), 'SimulationPage')
const SettingsPage = page(() => import('./pages/SettingsPage'), 'SettingsPage')
const HardwareSetupPage = page(() => import('./pages/HardwareSetupPage'), 'HardwareSetupPage')
const AutoMissionPage = page(() => import('./pages/AutoMissionPage'), 'AutoMissionPage')
const ReplayPage = page(() => import('./pages/ReplayPage'), 'ReplayPage')
const ReportsPage = page(() => import('./pages/ReportsPage'), 'ReportsPage')
const AcceptInvitePage = page(() => import('./pages/AcceptInvitePage'), 'AcceptInvitePage')

function Loading() {
  return (
    <div role="status" style={{ minHeight: '100vh', display: 'grid', placeItems: 'center', background: 'var(--dm-charcoal-950)', color: 'var(--dm-text-on-dark)', letterSpacing: '.1em', textTransform: 'uppercase', fontSize: '.85rem' }}>
      Loading…
    </div>
  )
}

const authed = (el: ReactNode) => <RequireAuth>{el}</RequireAuth>

const ROUTES: [string, ReactNode][] = [
  ['/fleet', <FleetPage />],
  ['/map', <MapPage />],
  ['/mission-control', <MissionControlPage />],
  ['/auto-mission', <AutoMissionPage />],
  ['/drone-setup', <HardwareSetupPage />],
  ['/missions', <MissionsPage />],
  ['/missions/:id/plan', <MissionWizardPage />],
  ['/missions/:id/simulate', <SimulationPage />],
  ['/missions/:id/replay', <ReplayPage />],
  ['/analytics', <AnalyticsPage />],
  ['/reports', <ReportsPage />],
  ['/settings', <SettingsPage />],
]

export function AppRouter() {
  return (
    <BrowserRouter>
      <Suspense fallback={<Loading />}>
        <Routes>
          <Route path="/" element={<LandingPage />} />
          <Route path="/login" element={<LoginPage />} />
          <Route path="/accept-invite" element={<AcceptInvitePage />} />
          {ROUTES.map(([path, el]) => <Route key={path} path={path} element={authed(el)} />)}
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </Suspense>
    </BrowserRouter>
  )
}
