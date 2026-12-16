/* Drone MatrX service worker (Sprint 10.4).
 *
 *  - App shell: navigations are network-first and fall back to the cached index.html,
 *    so the app opens offline; hashed /assets/* are cache-first (immutable names).
 *  - Map tiles: tiles the user has *viewed* are cached (no bulk prefetch, which the
 *    OpenStreetMap tile policy forbids). The cache is bounded; oldest entries are evicted.
 *  - API responses are never cached here (they may hold another user's data after
 *    logout). Offline data lives in IndexedDB, which is wiped on logout.
 *  - Bump VERSION to retire old caches on the next activation.
 */
const VERSION = 'v1'
const SHELL = `dm-shell-${VERSION}`
const TILES = 'dm-tiles-v1'
const KEEP = [SHELL, TILES]
let maxTiles = 3000
const TILE_RE = /\/\d+\/\d+\/\d+(@2x)?\.(png|jpe?g|webp)(\?.*)?$/i

self.addEventListener('install', (event) => {
  event.waitUntil(caches.open(SHELL).then((c) => c.addAll(['/', '/index.html'])).then(() => self.skipWaiting()))
})

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k.startsWith('dm-') && !KEEP.includes(k) && !k.startsWith('dm-data-')).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()),
  )
})

self.addEventListener('message', (event) => {
  const d = event.data || {}
  if (d.type === 'tile-limit' && Number.isFinite(d.max)) maxTiles = Math.max(100, Math.min(20000, d.max))
  if (d.type === 'clear-tiles') event.waitUntil(caches.delete(TILES))
})

let trimming = false
async function trimTiles() {
  if (trimming) return
  trimming = true
  try {
    const cache = await caches.open(TILES)
    const keys = await cache.keys() // insertion order: oldest first
    const excess = keys.length - maxTiles
    for (let i = 0; i < excess; i++) await cache.delete(keys[i])
  } finally {
    trimming = false
  }
}

async function tile(request) {
  const cache = await caches.open(TILES)
  const hit = await cache.match(request.url)
  if (hit) return hit
  let res
  try {
    // CORS request so the cached copy is a normal (not opaque, quota-padded) response
    res = await fetch(request.url, { mode: 'cors', credentials: 'omit' })
  } catch {
    try {
      res = await fetch(request)
    } catch {
      return new Response('', { status: 504, statusText: 'Tile unavailable offline' })
    }
  }
  if (res.ok) {
    await cache.put(request.url, res.clone())
    trimTiles()
  }
  return res
}

async function shellAsset(request) {
  const cache = await caches.open(SHELL)
  const hit = await cache.match(request)
  if (hit) return hit
  const res = await fetch(request)
  if (res.ok) cache.put(request, res.clone())
  return res
}

async function navigation(request) {
  try {
    const res = await fetch(request)
    if (res.ok) (await caches.open(SHELL)).put('/index.html', res.clone())
    return res
  } catch {
    return (await caches.match('/index.html', { cacheName: SHELL })) || Response.error()
  }
}

self.addEventListener('fetch', (event) => {
  const req = event.request
  if (req.method !== 'GET') return
  const url = new URL(req.url)
  if (url.origin === self.location.origin) {
    if (req.mode === 'navigate') return event.respondWith(navigation(req))
    if (url.pathname.startsWith('/assets/')) return event.respondWith(shellAsset(req))
    return // everything else same-origin (incl. any proxied API): network only
  }
  if (req.destination === 'image' && TILE_RE.test(url.pathname)) return event.respondWith(tile(req))
  // cross-origin API, WebSocket, video: not touched
})
