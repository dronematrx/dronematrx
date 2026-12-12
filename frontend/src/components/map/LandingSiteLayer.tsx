import { CircleMarker, Tooltip } from 'react-leaflet'
import type { LandingSite } from '../../api/safety'

const COLOR: Record<string, string> = { primary: '#22c55e', secondary: '#38bdf8', emergency_only: '#f59e0b' }

/** Safe landing sites: filled = usable now; hollow/grey = disabled, occupied or unavailable. */
export function LandingSiteLayer({ sites, selectedId, onSelect }: { sites: LandingSite[]; selectedId?: string | null; onSelect?: (s: LandingSite) => void }) {
  return (
    <>
      {sites.map((s) => {
        const usable = s.enabled && s.availability === 'available' && s.zone_ok !== false
        return (
          <CircleMarker key={s.id} center={[s.latitude, s.longitude]} radius={s.id === selectedId ? 10 : 7}
            pathOptions={{ color: usable ? COLOR[s.safety_class] : '#6b7280', weight: 2, fillColor: usable ? COLOR[s.safety_class] : '#111827', fillOpacity: usable ? 0.7 : 0.3, dashArray: usable ? undefined : '3 3' }}
            eventHandlers={onSelect ? { click: () => onSelect(s) } : undefined}>
            <Tooltip direction="top" offset={[0, -6]}>
              H · {s.name} · {s.safety_class.replace('_', ' ')}
              {!s.enabled ? ' · disabled' : s.availability !== 'available' ? ` · ${s.availability}` : ''}
              {s.zone_issue ? ` · ${s.zone_issue}` : ''}
            </Tooltip>
          </CircleMarker>
        )
      })}
    </>
  )
}
