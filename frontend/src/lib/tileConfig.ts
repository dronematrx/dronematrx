import { create } from 'zustand'
import { mapTilesConfig } from '../api/system'

export const FALLBACK_TILES = { tile_url: 'https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', attribution: '© OpenStreetMap contributors', max_cached_tiles: 3000 }

interface TileState { tile_url: string; attribution: string; max_cached_tiles: number; loaded: boolean; load: () => void }

/** Base-map source from the map_tiles plugin (organization setting); OSM until loaded or offline.
 * The limit is handed to the service worker, which bounds its tile cache. */
export const useTileConfig = create<TileState>((set, get) => ({
  ...FALLBACK_TILES,
  loaded: false,
  load: () => {
    if (get().loaded) return
    set({ loaded: true })
    mapTilesConfig()
      .then((c) => {
        set({ tile_url: c.tile_url, attribution: c.attribution, max_cached_tiles: c.max_cached_tiles })
        navigator.serviceWorker?.controller?.postMessage({ type: 'tile-limit', max: c.max_cached_tiles })
      })
      .catch(() => set({ loaded: false }))
  },
}))
