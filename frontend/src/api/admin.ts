import { API_BASE_URL } from '../lib/env'
import { getAccessToken } from '../lib/tokenStorage'
import { ApiError, apiFetch, errorMessage } from './client'
import { downloadAuthorized, qs } from './download'
import type { UserRole } from './types'

export interface Organization {
  id: string
  name: string
  slug: string
  description: string | null
  contact_email: string | null
  contact_phone: string | null
  address: string | null
  website: string | null
  timezone: string
  preferences: Record<string, string | number>
  operational_defaults: Record<string, number | boolean>
  has_logo: boolean
  subscription_tier: string
  updated_at: string | null
  preference_options: Record<string, string[] | [number, number]>
  default_ranges: Record<string, [number, number] | null>
}
export type OrganizationPatch = Partial<Pick<Organization, 'name' | 'description' | 'contact_email' | 'contact_phone' | 'address' | 'website' | 'timezone' | 'preferences' | 'operational_defaults'>>

export interface AdminUser { id: string; email: string; full_name: string; role: UserRole; active: boolean; last_login: string | null; created_at: string | null; deactivated_at: string | null }
export interface Invitation { id: string; email: string; full_name: string; role: UserRole; state: 'pending' | 'accepted' | 'revoked' | 'expired'; expires_at: string; created_at: string | null }
export interface AuditRow { id: string; timestamp: string | null; user_id: string | null; user_email: string | null; organization_id: string | null; action: string; resource: string; resource_id: string | null; outcome: 'success' | 'denied' | 'failure'; ip_address: string | null; metadata: Record<string, unknown> }
export interface AuditFilter { start?: string; end?: string; user_id?: string; action?: string; resource?: string; outcome?: string; q?: string }

export const getOrganization = () => apiFetch<Organization>('/organization')
export const patchOrganization = (body: OrganizationPatch) => apiFetch<Organization>('/organization', { method: 'PATCH', body })

export async function uploadLogo(file: File): Promise<void> {
  const fd = new FormData()
  fd.append('file', file)
  const token = getAccessToken()
  const res = await fetch(`${API_BASE_URL}/organization/logo`, { method: 'PUT', body: fd, headers: token ? { Authorization: `Bearer ${token}` } : {} })
  if (!res.ok) throw new ApiError(res.status, errorMessage(await res.json().catch(() => undefined), 'Upload failed'))
}
export async function fetchLogoUrl(): Promise<string | null> {
  const token = getAccessToken()
  const res = await fetch(`${API_BASE_URL}/organization/logo`, { headers: token ? { Authorization: `Bearer ${token}` } : {} })
  if (!res.ok) return null
  return URL.createObjectURL(await res.blob())
}

export const listUsers = () => apiFetch<{ users: AdminUser[]; invitations: Invitation[]; roles: UserRole[]; me: string }>('/users')
export const createUser = (body: { email: string; full_name: string; role: UserRole; password: string }) => apiFetch<AdminUser>('/users', { method: 'POST', body })
export const patchUser = (id: string, body: Partial<{ full_name: string; role: UserRole; active: boolean; password: string }>) => apiFetch<AdminUser>(`/users/${id}`, { method: 'PATCH', body })
export const deleteUser = (id: string, confirmEmail: string) => apiFetch<void>(`/users/${id}${qs({ confirm: confirmEmail })}`, { method: 'DELETE' })
export const userActivity = (id: string) => apiFetch<{ user: AdminUser; activity: Pick<AuditRow, 'id' | 'action' | 'resource' | 'resource_id' | 'outcome' | 'timestamp'>[] }>(`/users/${id}/activity`)
export const inviteUser = (body: { email: string; full_name: string; role: UserRole }) => apiFetch<Invitation & { token: string; accept_path: string }>('/users/invitations', { method: 'POST', body })
export const revokeInvite = (id: string) => apiFetch<void>(`/users/invitations/${id}`, { method: 'DELETE' })

export const listAudit = (f: AuditFilter, page = 1, pageSize = 50) =>
  apiFetch<{ items: AuditRow[]; total: number; page: number; page_size: number; facets: { actions: string[]; resources: string[]; outcomes: string[] } }>(`/audit-logs${qs({ ...f, page, page_size: pageSize })}`)
export const exportAudit = (f: AuditFilter) => downloadAuthorized(`/audit-logs/export.csv${qs({ ...f })}`, 'audit_log.csv')
