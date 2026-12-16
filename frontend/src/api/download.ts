import { API_BASE_URL } from '../lib/env'
import { getAccessToken } from '../lib/tokenStorage'
import { ApiError, errorMessage } from './client'

/** Authorised download (CSV exports): fetch with the bearer token, save as a blob.
 * Never puts the token in a URL. */
export async function downloadAuthorized(path: string, fallbackName: string): Promise<string> {
  const token = getAccessToken()
  const res = await fetch(`${API_BASE_URL}${path}`, { headers: token ? { Authorization: `Bearer ${token}` } : {} })
  if (!res.ok) {
    let data: unknown
    try {
      data = await res.json()
    } catch {
      data = undefined
    }
    throw new ApiError(res.status, errorMessage(data, res.statusText || 'Export failed'))
  }
  const cd = res.headers.get('content-disposition') ?? ''
  const name = /filename="?([^";]+)"?/.exec(cd)?.[1] ?? fallbackName
  const blob = await res.blob()
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = name
  document.body.appendChild(a)
  a.click()
  a.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
  return name
}

export function qs(params: Record<string, string | number | boolean | null | undefined>): string {
  const p = new URLSearchParams()
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null && v !== '') p.set(k, String(v))
  const s = p.toString()
  return s ? `?${s}` : ''
}
