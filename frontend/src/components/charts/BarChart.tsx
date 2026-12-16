import { useState } from 'react'
import { ChartTooltip, Legend, Swatch } from './Tooltip'
import { VIZ, fmtNum, niceMax, ticks } from './theme'
import { useWidth } from './useWidth'

/** Rect with only the top corners rounded: the data end is rounded, the baseline end square. */
function topRounded(x: number, y: number, w: number, h: number, r: number): string {
  const rr = Math.min(r, w / 2, h)
  return `M${x},${y + h}V${y + rr}Q${x},${y} ${x + rr},${y}H${x + w - rr}Q${x + w},${y} ${x + w},${y + rr}V${y + h}Z`
}

export interface BarSeries { key: string; label: string; color: string }
export interface BarDatum { id: string; label: string; values: Record<string, number>; title?: string }

interface Props {
  data: BarDatum[]
  series: BarSeries[]
  unit?: string
  height?: number
  /** click a bar (drill-down) */
  onSelect?: (d: BarDatum) => void
  selectedId?: string | null
  ariaLabel: string
  testId?: string
}

/** Vertical (stacked when >1 series) bars. Thin marks, 2px gaps between stacked segments,
 * 4px rounded top, recessive grid; hover tooltip on the whole column (bigger hit target). */
export function BarChart({ data, series, unit = '', height = 220, onSelect, selectedId, ariaLabel, testId }: Props) {
  const [ref, width] = useWidth<HTMLDivElement>()
  const [hover, setHover] = useState<number | null>(null)
  const m = { t: 10, r: 12, b: 26, l: 48 }
  const w = width - m.l - m.r
  const h = height - m.t - m.b
  const totals = data.map((d) => series.reduce((s, k) => s + (d.values[k.key] || 0), 0))
  const max = niceMax(Math.max(0, ...totals))
  const step = data.length ? w / data.length : w
  const bw = Math.max(2, Math.min(36, step * 0.62))
  const y = (v: number) => h - (v / max) * h
  const labelEvery = Math.max(1, Math.ceil(data.length / Math.max(1, Math.floor(w / 56))))

  return (
    <div ref={ref} style={{ position: 'relative', width: '100%', minWidth: 0, overflow: 'hidden' }} data-testid={testId}>
      {series.length > 1 && <Legend items={series.map((s) => ({ label: s.label, color: s.color }))} />}
      <svg width={width} height={height} style={{ display: 'block' }} role={onSelect ? 'group' : 'img'} aria-label={ariaLabel} onMouseLeave={() => setHover(null)}>
        <g transform={`translate(${m.l},${m.t})`}>
          {ticks(max).map((t) => (
            <g key={t}>
              <line x1={0} x2={w} y1={y(t)} y2={y(t)} stroke={t === 0 ? VIZ.axis : VIZ.grid} strokeWidth={1} />
              <text x={-6} y={y(t)} dy="0.32em" textAnchor="end" fontSize={10} fill={VIZ.ink2}>{fmtNum(t)}</text>
            </g>
          ))}
          {data.map((d, i) => {
            const cx = i * step + step / 2
            let acc = 0
            const segs = series.map((s, si) => {
              const v = d.values[s.key] || 0
              const y0 = y(acc)
              acc += v
              const y1 = y(acc)
              const hh = Math.max(0, y0 - y1 - (si > 0 && v > 0 ? 2 : 0))
              const top = si === series.length - 1 || series.slice(si + 1).every((n) => !(d.values[n.key] > 0))
              return v > 0 ? (
                <path key={s.key} d={topRounded(cx - bw / 2, y1, bw, hh, top ? 4 : 0)} fill={s.color} opacity={selectedId && selectedId !== d.id ? 0.45 : 1} />
              ) : null
            })
            return (
              <g key={d.id}>
                {segs}
                {i % labelEvery === 0 && <text x={cx} y={h + 16} textAnchor="middle" fontSize={10} fill={VIZ.ink2}>{d.label}</text>}
                <rect
                  x={i * step}
                  y={0}
                  width={step}
                  height={h}
                  fill="transparent"
                  style={{ cursor: onSelect ? 'pointer' : 'default' }}
                  onMouseEnter={() => setHover(i)}
                  onClick={() => onSelect?.(d)}
                  data-testid={testId ? `${testId}-bar` : undefined}
                  // clickable bars are buttons (keyboard too); plain bars are covered by the chart's label
                  role={onSelect ? 'button' : undefined}
                  tabIndex={onSelect ? 0 : undefined}
                  onKeyDown={onSelect ? (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onSelect(d) } } : undefined}
                  aria-label={onSelect ? `${d.label}: ${fmtNum(totals[i])} ${unit}` : undefined}
                />
              </g>
            )
          })}
        </g>
      </svg>
      {hover != null && data[hover] && (
        <ChartTooltip x={m.l + hover * step + step / 2} y={m.t + y(totals[hover])} width={width}>
          <div style={{ fontWeight: 700, marginBottom: 4 }}>{data[hover].title ?? data[hover].label}</div>
          {series.map((s) => (
            <div key={s.key}><Swatch color={s.color} />{s.label}: <strong>{fmtNum(data[hover].values[s.key] || 0, 4)}</strong> {unit}</div>
          ))}
          {onSelect && <div style={{ color: VIZ.ink2, marginTop: 4 }}>Click for details</div>}
        </ChartTooltip>
      )}
    </div>
  )
}
