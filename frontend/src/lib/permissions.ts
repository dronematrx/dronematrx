import { useAuthStore } from '../store/useAuthStore'

/** Permission names mirror backend/app/core/permissions.py. The server enforces them on
 * every API call; the UI only uses them to hide what would be refused anyway. */
export type Permission =
  | 'fleet.view' | 'missions.view' | 'analytics.view' | 'notifications.view' | 'geofences.view' | 'organization.view'
  | 'fleet.manage' | 'missions.manage' | 'geofences.manage' | 'sites.manage' | 'offline.sync'
  | 'analytics.export' | 'reports.create'
  | 'system.view' | 'plugins.view' | 'plugins.manage' | 'organization.manage' | 'users.view' | 'users.manage' | 'audit.view' | 'audit.export'
  | 'api_keys.manage'

export function hasPermission(perms: string[] | undefined, p: Permission): boolean {
  return !!perms && perms.includes(p)
}

export function useCan(p: Permission): boolean {
  return useAuthStore((s) => hasPermission(s.user?.permissions, p))
}
