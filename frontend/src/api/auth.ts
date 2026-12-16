import { apiFetch } from './client'
import type { TokenResponse, User } from './types'

export function login(email: string, password: string): Promise<TokenResponse> {
  return apiFetch<TokenResponse>('/auth/login', { method: 'POST', body: { email, password }, auth: false })
}

export function me(): Promise<User> {
  return apiFetch<User>('/auth/me')
}

/** Revokes every token issued to this user (server-side token_version bump). */
export function logout(): Promise<void> {
  return apiFetch<void>('/auth/logout', { method: 'POST', timeoutMs: 5000 })
}

export function acceptInvite(token: string, password: string, fullName?: string): Promise<TokenResponse> {
  return apiFetch<TokenResponse>('/auth/accept-invite', { method: 'POST', body: { token, password, full_name: fullName || null }, auth: false })
}
