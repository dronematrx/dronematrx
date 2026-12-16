import { create } from 'zustand'
import * as authApi from '../api/auth'
import { authEvents } from '../api/client'
import type { User } from '../api/types'
import { clearTokens, getAccessToken, setTokens } from '../lib/tokenStorage'

interface AuthState {
  user: User | null
  status: 'idle' | 'loading' | 'authenticated' | 'unauthenticated'
  error: string | null
  login: (email: string, password: string) => Promise<void>
  logout: () => void
  bootstrap: () => Promise<void>
}

export const useAuthStore = create<AuthState>((set) => ({
  user: null,
  status: 'idle',
  error: null,

  login: async (email, password) => {
    set({ status: 'loading', error: null })
    try {
      const res = await authApi.login(email, password)
      setTokens(res.access_token, res.refresh_token)
      // /auth/me carries the permission list the UI uses to hide what the API would refuse
      const user = await authApi.me().catch(() => res.user)
      set({ user, status: 'authenticated', error: null })
    } catch (err) {
      const message = err instanceof Error ? err.message : 'Login failed'
      set({ status: 'unauthenticated', error: message })
      throw err
    }
  },

  logout: () => {
    // Revoke on the server (best effort: offline logout still clears this device)
    void authApi.logout().catch(() => undefined)
    clearTokens()
    void import('../offline/db').then((m) => m.clearOfflineData()).catch(() => undefined)
    void import('./useNotificationStore').then((m) => m.useNotificationStore.getState().reset()).catch(() => undefined)
    set({ user: null, status: 'unauthenticated' })
  },

  bootstrap: async () => {
    if (!getAccessToken()) {
      set({ status: 'unauthenticated' })
      return
    }
    set({ status: 'loading' })
    try {
      const user = await authApi.me()
      set({ user, status: 'authenticated' })
      void import('../offline/db').then((m) => m.rememberUser(user)).catch(() => undefined)
    } catch (err) {
      // Offline start: keep the session usable for cached data if this device was signed in
      // before (the token is re-validated by the server on reconnection).
      const offline = err instanceof Error && 'code' in err && (err as { code: string | null }).code === 'NETWORK'
      if (offline) {
        const cached = await import('../offline/db').then((m) => m.lastUser()).catch(() => null)
        if (cached) {
          set({ user: cached, status: 'authenticated' })
          return
        }
      }
      clearTokens()
      set({ user: null, status: 'unauthenticated' })
    }
  },
}))

authEvents.addEventListener('unauthorized', () => {
  useAuthStore.setState({ user: null, status: 'unauthenticated' })
})
