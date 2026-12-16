import { useState } from 'react'
import { ChartTooltip, Legend, Swatch } from './Tooltip'
import { VIZ, fmtNum, niceMax, ticks } from './theme'
import { useWidth } from './useWidth'

export interface LineSeries { key: string; label: string; color: string; values: (number | null)[]; dashed?: boolean }

interface Props {
  labels: string[]
  series: LineSeries[]
  unit?: string
  height?: number
  yMax?: number
  ariaLabel: string
  testId?: string
}

/** 2px lines, gaps where there is no data (null is not zero), crosshair + tooltip. */
export function LineChart({ labels, series, unit = '', height = 220, yMax, ariaLabel, testId }: Props) {
  const [ref, width] = useWidth<HTMLDivElement>()
  const [hover, setHover] = useState<number | null>(null)
  const m = { t: 10, r: 14, b: 26, l: 44 }
  const w = width - m.l - m.r
  const h = height - m.t - m.b
  const all = series.flatMap((s) => s.values.filter((v): v is number => v != null))
  const max = yMax ?? niceMax(Math.max(0, ...all))
  const n = labels.length
  const x = (i: number) => (n <= 1 ? w / 2 : (i / (n - 1)) * w)
  const y = (v: number) => h - (Math.min(v, max) / max) * h
  const labelEvery = Math.max(1, Math.ceil(n / Math.max(1, Math.floor(w / 56))))

  const path = (vals: (number | null)[]) => {
    let d = ''
    let pen = false
    vals.forEach((v, i) => {
      if (v == null) {
        pen = false
        return
      }
      d += `${pen ? 'L' : 'M'}${x(i).toFixed(1)},${y(v).toFixed(1)}`
      pen = true
    })
    return d
  }

  const onMove = (e: React.MouseEvent<SVGRectElement>) => {
    const box = e.currentTarget.getBoundingClientRect()
    const px = e.clientX - box.left
    setHover(n <= 1 ? 0 : Math.round((px / w) * (n - 1)))
  }

  return (
    <div ref={ref} style={{ position: 'relative', width: '100%', minWidth: 0, overflow: 'hidden' }} data-testid={testId}>
      {series.length > 1 && <Legend items={series.map((s) => ({ label: s.label, color: s.color }))} />}
      <svg width={width} height={height} style={{ display: 'block' }} role="img" aria-label={ariaLabel}>
        <g transform={`translate(${m.l},${m.t})`}>
          {ticks(max).map((t) => (
            <g key={t}>
              <line x1={0} x2={w} y1={y(t)} y2={y(t)} stroke={t === 0 ? VIZ.axis : VIZ.grid} />
              <text x={-6} y={y(t)} dy="0.32em" textAnchor="end" fontSize={10} fill={VIZ.ink2}>{fmtNum(t)}</text>
            </g>
          ))}
          {labels.map((l, i) => i % labelEvery === 0 && <text key={i} x={x(i)} y={h + 16} textAnchor="middle" fontSize={10} fill={VIZ.ink2}>{l}</text>)}
          {series.map((s) => (
            <g key={s.key}>
              <path d={path(s.values)} fill="none" stroke={s.color} strokeWidth={2} strokeDasharray={s.dashed ? '5 4' : undefined} strokeLinejoin="round" strokeLinecap="round" />
              {/* isolated points (neighbours missing) still need a visible mark */}
              {s.values.map((v, i) => v != null && s.values[i - 1] == null && s.values[i + 1] == null ? <circle key={i} cx={x(i)} cy={y(v)} r={4} fill={s.color} stroke={VIZ.surface} strokeWidth={2} /> : null)}
            </g>
          ))}
          {hover != null && (
            <g>
              <line x1={x(hover)} x2={x(hover)} y1={0} y2={h} stroke={VIZ.ink2} strokeDasharray="3 3" />
              {series.map((s) => s.values[hover] != null && <circle key={s.key} cx={x(hover)} cy={y(s.values[hover] as number)} r={4.5} fill={s.color} stroke={VIZ.surface} strokeWidth={2} />)}
            </g>
          )}
          <rect x={0} y={0} width={w} height={h} fill="transparent" onMouseMove={onMove} onMouseLeave={() => setHover(null)} />
        </g>
      </svg>
      {hover != null && (
        <ChartTooltip x={m.l + x(hover)} y={m.t + 10} width={width}>
          <div style={{ fontWeight: 700, marginBottom: 4 }}>{labels[hover]}</div>
          {series.map((s) => (
            <div key={s.key}><Swatch color={s.color} />{s.label}: <strong>{s.values[hover] == null ? 'no data' : `${fmtNum(s.values[hover], 2)} ${unit}`}</strong></div>
          ))}
        </ChartTooltip>
      )}
    </div>
  )
}
