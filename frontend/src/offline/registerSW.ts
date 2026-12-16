/** Registers the service worker in production builds (or when VITE_ENABLE_SW=true).
 * Dev servers and the E2E dev build skip it so stale caches never hide code changes. */
export function registerServiceWorker(): void {
  const enabled = import.meta.env.PROD || import.meta.env.VITE_ENABLE_SW === 'true'
  if (!enabled || typeof navigator === 'undefined' || !('serviceWorker' in navigator)) return
  window.addEventListener('load', () => {
    navigator.serviceWorker.register('/sw.js').catch(() => undefined)
  })
}
