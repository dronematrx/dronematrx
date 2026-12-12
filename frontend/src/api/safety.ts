import { apiFetch } from './client'

export type Availability = 'available' | 'occupied' | 'unavailable'
export type SafetyClass = 'primary' | 'secondary' | 'emergency_only'

export interface LandingSite {
  id: string
  name: string
  latitude: number
  longitude: number
  altitude_m: number | null
  enabled: boolean
  availability: Availability
  safety_class: SafetyClass
  notes: string | null
  zone_ok?: boolean
  zone_issue?: string | null
}

export interface RecoveryPolicy {
  geofence_action: 'rtl' | 'alert_only'
  geofence_grace_s: number
  link_loss_timeout_s: number
  link_loss_action: 'safe_site' | 'vehicle_failsafe'
  low_battery_pct: number
  battery_reserve_pct: number
  low_battery_action: 'safe_site' | 'rtl' | 'vehicle_failsafe'
  auto_rth: { simulation: boolean; hardware: boolean }
  telemetry_max_age_s: number
  check_hz: number
  max_alt_m: number
}

export interface SafetyEvent {
  id: string
  kind: string
  severity: 'info' | 'warning' | 'critical'
  source: string
  message: string
  occurred_at: string
  drone_id: string | null
  response_status: string | null
  details: Record<string, unknown>
}

export interface NearestSite {
  site: { id: string; name: string; latitude: number; longitude: number; safety_class: string } | null
  distance_m: number | null
  eta_s: number | null
  reason: string
  rejected: { id: string; name: string; reason: string }[]
  elapsed_ms: number
}

export const listSites = () => apiFetch<LandingSite[]>('/safety/landing-sites')
export const createSite = (s: Partial<LandingSite>) => apiFetch<LandingSite>('/safety/landing-sites', { method: 'POST', body: s })
export const updateSite = (id: string, s: Partial<LandingSite>) => apiFetch<LandingSite>(`/safety/landing-sites/${id}`, { method: 'PATCH', body: s })
export const deleteSite = (id: string) => apiFetch<void>(`/safety/landing-sites/${id}`, { method: 'DELETE' })
export const nearestSite = (lat: number, lon: number, battery?: number) =>
  apiFetch<NearestSite>(`/safety/landing-sites/nearest?lat=${lat}&lon=${lon}${battery != null ? `&battery=${battery}` : ''}`)
export const getPolicy = () => apiFetch<RecoveryPolicy>('/safety/policy')
export const putPolicy = (p: Partial<RecoveryPolicy>) => apiFetch<RecoveryPolicy>('/safety/policy', { method: 'PUT', body: p })
export const recentSafetyEvents = (limit = 20) => apiFetch<SafetyEvent[]>(`/safety/events?limit=${limit}`)

/** Event kinds raised by the runtime safety monitor (not mission bookkeeping). */
export const SAFETY_KINDS = new Set([
  'geofence_breach', 'geofence_response', 'geofence_breach_cleared', 'geofence_unverifiable', 'geofence_verified', 'link_lost', 'link_restored',
  'battery_low', 'safe_site_selected', 'safe_site_unavailable', 'safe_site_arrival', 'safe_site_landed', 'safety_command',
])
