export const SEVERITY_COLOR: Record<string, string> = {
  critical: 'var(--dm-status-alert, #e5484d)',
  warning: 'var(--dm-status-warning, #f5a524)',
  success: 'var(--dm-status-ok, #30a46c)',
  info: 'var(--dm-status-info, #3e9cff)',
}
export const CATEGORY_LABEL: Record<string, string> = {
  mission: 'Mission', mission_complete: 'Mission complete', mission_failed: 'Mission failed', geofence: 'Geofence',
  battery: 'Battery', link: 'Link', safety: 'Safety', recovery: 'Recovery', system: 'System', plugin: 'Plugin', user: 'User',
}
export function relTime(iso: string | null): string {
  if (!iso) return ''
  const s = Math.round((Date.now() - Date.parse(iso)) / 1000)
  if (s < 60) return `${Math.max(0, s)} s ago`
  if (s < 3600) return `${Math.round(s / 60)} min ago`
  if (s < 86400) return `${Math.round(s / 3600)} h ago`
  return new Date(iso).toLocaleString()
}
