import { apiFetch } from './client'
import { qs } from './download'

export type HealthStatus = 'ok' | 'degraded' | 'down' | 'disabled' | 'not_used' | 'unknown'
export interface HealthComponent { name: string; label: string; status: HealthStatus; message: string; latency_ms: number | null; details: Record<string, unknown>; checked_at: string; last_success_at: string | null }
export interface SystemHealth { overall: 'ok' | 'degraded' | 'down'; checked_at: string; duration_ms: number; components: HealthComponent[] }

export interface ConfigField { type: string; default?: unknown; min?: number; max?: number; label?: string; help?: string }
export interface Plugin {
  key: string; name: string; description: string; version: string | null; toggleable: boolean; enabled: boolean
  config: Record<string, unknown>; config_fields: Record<string, ConfigField>
  secrets: { name: string; configured: boolean }[]
  status: string; last_checked_at: string | null; last_success_at: string | null; last_error: string | null
}

export interface AppNotification {
  id: string; category: string; severity: 'info' | 'success' | 'warning' | 'critical'; title: string; body: string
  drone_id: string | null; mission_id: string | null; source: string; details: Record<string, unknown>
  created_at: string | null; personal: boolean; read: boolean; archived: boolean
}
export interface NotificationQuery { category?: string; unread_only?: boolean; include_archived?: boolean; start?: string; end?: string; after?: string; page?: number; page_size?: number }

export const getHealth = (refresh = false) => apiFetch<SystemHealth>(`/system/health${qs({ refresh })}`, { timeoutMs: 20_000 })
export const listPlugins = () => apiFetch<Plugin[]>('/plugins')
export const patchPlugin = (key: string, body: { enabled?: boolean; config?: Record<string, unknown>; confirm?: boolean }) => apiFetch<Plugin>(`/plugins/${key}`, { method: 'PATCH', body })
export const validatePlugin = (key: string, config: Record<string, unknown>) => apiFetch<{ valid: boolean; config: Record<string, unknown> }>(`/plugins/${key}/validate`, { method: 'POST', body: { config } })
export const testPlugin = (key: string) => apiFetch<Plugin & { ok: boolean; message: string }>(`/plugins/${key}/test`, { method: 'POST', timeoutMs: 20_000 })
export const mapTilesConfig = () => apiFetch<{ enabled: boolean; tile_url: string; attribution: string; offline_prefetch: boolean; max_cached_tiles: number }>('/plugins/map_tiles/client-config')

export const listNotifications = (q: NotificationQuery = {}) => apiFetch<{ items: AppNotification[]; total: number; unread: number; page: number; page_size: number }>(`/notifications${qs({ ...q })}`)
export const unreadCount = () => apiFetch<{ unread: number }>('/notifications/unread-count')
export const markRead = (ids: string[], read = true) => apiFetch<{ updated: number; unread: number }>('/notifications/read', { method: 'POST', body: { ids, read } })
export const markAllRead = () => apiFetch<{ updated: number; unread: number }>('/notifications/read-all', { method: 'POST' })
export const archiveNotifications = (ids: string[]) => apiFetch<{ updated: number; unread: number }>('/notifications/archive', { method: 'POST', body: { ids } })
