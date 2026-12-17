import { apiFetch } from './client'

/** Keys for external applications (public API, /api/v1). A key can never be ADMIN. */
export type ApiKeyRole = 'OBSERVER' | 'ANALYST' | 'OPERATOR'

export interface ApiKey {
  id: string
  name: string
  prefix: string
  role: ApiKeyRole
  state: 'active' | 'revoked' | 'expired' | 'owner_inactive'
  owner_email: string | null
  rate_limit_per_min: number
  created_at: string
  expires_at: string | null
  revoked_at: string | null
  last_used_at: string | null
  request_count: number
  rotated_from_id: string | null
}
/** `api_key` is the full key. The server returns it once and stores only a hash. */
export type NewApiKey = ApiKey & { api_key: string }
export interface ApiKeyCreate { name: string; role: ApiKeyRole; expires_in_days: number | null; rate_limit_per_min?: number | null }

const BASE = '/api/v1/api-keys'
interface Item<T> { data: T }
interface Page<T> { data: T[]; pagination: { page: number; page_size: number; total: number; total_pages: number } }

export const listApiKeys = (page = 1) => apiFetch<Page<ApiKey>>(`${BASE}?page=${page}&page_size=50`)
export const createApiKey = (body: ApiKeyCreate) => apiFetch<Item<NewApiKey>>(BASE, { method: 'POST', body }).then((r) => r.data)
export const revokeApiKey = (id: string) => apiFetch<Item<ApiKey>>(`${BASE}/${id}`, { method: 'DELETE' }).then((r) => r.data)
export const rotateApiKey = (id: string, overlap_hours: number) =>
  apiFetch<Item<NewApiKey>>(`${BASE}/${id}/rotate`, { method: 'POST', body: { overlap_hours } }).then((r) => r.data)
