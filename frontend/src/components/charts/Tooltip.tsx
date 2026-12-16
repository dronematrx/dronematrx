import type { ReactNode } from 'react'
import { VIZ } from './theme'

export function ChartTooltip({ x, y, width, children }: { x: number; y: number; width: number; children: ReactNode }) {
  const left = Math.min(Math.max(8, x + 12), width - 200)
  return (
    <div role="tooltip" data-testid="chart-tooltip" style={{ position: 'absolute', left, top: Math.max(0, y - 10), pointerEvents: 'none', background: '#11131a', color: VIZ.ink, border: '1px solid rgba(255,255,255,.12)', borderRadius: 6, padding: '.45rem .6rem', fontSize: '.75rem', minWidth: 140, maxWidth: 260, boxShadow: '0 .4rem 1rem rgb(0 0 0 / .4)', zIndex: 5 }}>
      {children}
    </div>
  )
}

export function Swatch({ color }: { color: string }) {
  return <span aria-hidden style={{ display: 'inline-block', width: 10, height: 10, borderRadius: 2, background: color, marginRight: 6, verticalAlign: 'middle' }} />
}

export function Legend({ items }: { items: { label: string; color: string }[] }) {
  return (
    <div style={{ display: 'flex', gap: '1rem', flexWrap: 'wrap', fontSize: '.75rem', color: VIZ.ink2 }}>
      {items.map((i) => (
        <span key={i.label}><Swatch color={i.color} />{i.label}</span>
      ))}
    </div>
  )
}
