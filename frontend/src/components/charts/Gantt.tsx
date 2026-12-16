import { useMemo, useState } from 'react'
import { ZoomIn, ZoomOut, Maximize2 } from 'lucide-react'
import { ChartTooltip, Legend } from './Tooltip'
import { VIZ } from './theme'
import { useWidth } from './useWidth'

export interface GanttBar { id: string; row: string; label: string; start: number; end: number; color: string; planned?: boolean; status?: string; detail?: string[]; onClick?: () => void }
export interface GanttMarker { id: string; row: string | null; at: number; label: string }

interface Props { bars: GanttBar[]; markers: GanttMarker[]; domain: [number, number]; legend: { label: string; color: string }[]; testId?: string }

const ROW_H = 24
const MIN_SPAN = 15 * 60 * 1000

/** Mission timeline: one row per mission / simulation run, zoom (buttons or wheel) and pan
 * (drag), hover tooltips, click to open the mission. Recovery events are diamond markers. */
export function Gantt({ bars, markers, domain, legend, testId }: Props) {
  const [ref, width] = useWidth<HTMLDivElement>()
  const [view, setView] = useState<[number, number]>(domain)
  const [hover, setHover] = useState<{ x: number; y: number; lines: string[] } | null>(null)
  const [drag, setDrag] = useState<{ x: number; view: [number, number] } | null>(null)
  const rows = useMemo(() => Array.from(new Set(bars.map((b) => b.row))), [bars])
  const labelW = Math.min(220, Math.max(120, width * 0.25))
  const m = { t: 22, r: 12, b: 8, l: labelW }
  const w = width - m.l - m.r
  const height = m.t + m.b + Math.max(1, rows.length) * ROW_H
  const [v0, v1] = view
  const x = (t: number) => ((t - v0) / (v1 - v0)) * w

  const zoom = (factor: number, centre = (v0 + v1) / 2) => {
    const span = Math.max(MIN_SPAN, Math.min(domain[1] - domain[0], (v1 - v0) * factor))
    let a = centre - (centre - v0) * (span / (v1 - v0))
    a = Math.max(domain[0], Math.min(a, domain[1] - span))
    setView([a, a + span])
  }
  const axisTicks = useMemo(() => {
    const span = v1 - v0
    const steps = [3600e3, 3 * 3600e3, 6 * 3600e3, 12 * 3600e3, 86400e3, 2 * 86400e3, 7 * 86400e3, 14 * 86400e3, 30 * 86400e3, 91 * 86400e3]
    const step = steps.find((s) => span / s <= Math.max(2, w / 90)) ?? steps[steps.length - 1]
    const out: number[] = []
    for (let t = Math.ceil(v0 / step) * step; t <= v1; t += step) out.push(t)
    return { out, step }
  }, [v0, v1, w])
  const fmtTick = (t: number) => {
    const d = new Date(t)
    return axisTicks.step < 86400e3 ? d.toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }) : d.toLocaleDateString(undefined, { month: 'short', day: 'numeric' })
  }

  return (
    <div ref={ref} style={{ position: 'relative', width: '100%', minWidth: 0, overflow: 'hidden' }} data-testid={testId}>
      <div style={{ display: 'flex', gap: '.5rem', alignItems: 'center', marginBottom: '.4rem', flexWrap: 'wrap' }}>
        <Legend items={legend} />
        <span style={{ marginLeft: 'auto', display: 'flex', gap: 4 }}>
          <button type="button" className="dm-btn" aria-label="Zoom in" onClick={() => zoom(0.5)} data-testid="gantt-zoom-in"><ZoomIn size={14} /></button>
          <button type="button" className="dm-btn" aria-label="Zoom out" onClick={() => zoom(2)}><ZoomOut size={14} /></button>
          <button type="button" className="dm-btn" aria-label="Reset zoom" onClick={() => setView(domain)}><Maximize2 size={14} /></button>
        </span>
      </div>
      {rows.length === 0 ? (
        <p style={{ color: VIZ.ink2, fontSize: '.85rem' }}>No missions or simulation runs in this range.</p>
      ) : (
        <div style={{ maxHeight: 420, overflowY: 'auto' }}>
          <svg
            width={width}
            height={height}
            role="img"
            aria-label="Mission timeline"
            style={{ cursor: drag ? 'grabbing' : 'grab', userSelect: 'none' }}
            onWheel={(e) => {
              if (!e.ctrlKey && !e.altKey) return // plain wheel scrolls the page
              const box = e.currentTarget.getBoundingClientRect()
              zoom(e.deltaY < 0 ? 0.8 : 1.25, v0 + ((e.clientX - box.left - m.l) / w) * (v1 - v0))
            }}
            onMouseDown={(e) => setDrag({ x: e.clientX, view })}
            onMouseUp={() => setDrag(null)}
            onMouseLeave={() => { setDrag(null); setHover(null) }}
            onMouseMove={(e) => {
              if (!drag) return
              const dt = ((e.clientX - drag.x) / w) * (drag.view[1] - drag.view[0])
              const span = drag.view[1] - drag.view[0]
              const a = Math.max(domain[0], Math.min(drag.view[0] - dt, domain[1] - span))
              setView([a, a + span])
            }}
          >
            <defs>
              <clipPath id="gantt-clip"><rect x={0} y={-m.t} width={w} height={height} /></clipPath>
            </defs>
            <g transform={`translate(${m.l},${m.t})`}>
              {axisTicks.out.map((t) => (
                <g key={t}>
                  <line x1={x(t)} x2={x(t)} y1={-4} y2={rows.length * ROW_H} stroke={VIZ.grid} />
                  <text x={x(t)} y={-8} textAnchor="middle" fontSize={10} fill={VIZ.ink2}>{fmtTick(t)}</text>
                </g>
              ))}
              {rows.map((r, i) => (
                <text key={r} x={-8} y={i * ROW_H + ROW_H / 2} dy="0.32em" textAnchor="end" fontSize={11} fill={VIZ.ink}>
                  {r.length > 30 ? `${r.slice(0, 29)}…` : r}
                </text>
              ))}
              <g clipPath="url(#gantt-clip)">
                {bars.map((b) => {
                  const row = rows.indexOf(b.row)
                  const x0 = x(b.start)
                  const bwid = Math.max(b.planned ? 0 : 3, x(b.end) - x0)
                  const yy = row * ROW_H + 5
                  const show = (e: React.MouseEvent) => {
                    const box = ((e.currentTarget as SVGGraphicsElement).ownerSVGElement as SVGSVGElement).getBoundingClientRect()
                    setHover({ x: e.clientX - box.left, y: e.clientY - box.top, lines: [b.label, ...(b.detail ?? [])] })
                  }
                  return b.planned ? (
                    <circle key={b.id} cx={x0} cy={yy + 7} r={5} fill="none" stroke={b.color} strokeWidth={2} onMouseEnter={show} onClick={b.onClick} style={{ cursor: 'pointer' }} data-testid="gantt-bar" />
                  ) : (
                    <rect key={b.id} x={x0} y={yy} width={bwid} height={14} rx={4} fill={b.color} stroke={b.status === 'aborted' ? VIZ.critical : 'none'} strokeWidth={2} onMouseEnter={show} onMouseMove={show} onClick={b.onClick} style={{ cursor: 'pointer' }} data-testid="gantt-bar" />
                  )
                })}
                {markers.map((mk) => {
                  const row = mk.row ? rows.indexOf(mk.row) : -1
                  const cy = row >= 0 ? row * ROW_H + 12 : -2
                  const cx = x(mk.at)
                  return (
                    <path
                      key={mk.id}
                      d={`M${cx},${cy - 6}L${cx + 6},${cy}L${cx},${cy + 6}L${cx - 6},${cy}Z`}
                      fill={VIZ.critical}
                      stroke={VIZ.surface}
                      strokeWidth={2}
                      onMouseEnter={(e) => {
                        const box = ((e.currentTarget as SVGGraphicsElement).ownerSVGElement as SVGSVGElement).getBoundingClientRect()
                        setHover({ x: e.clientX - box.left, y: e.clientY - box.top, lines: [mk.label, new Date(mk.at).toLocaleString()] })
                      }}
                    />
                  )
                })}
              </g>
            </g>
          </svg>
        </div>
      )}
      {hover && (
        <ChartTooltip x={hover.x} y={hover.y + 30} width={width}>
          <div style={{ fontWeight: 700 }}>{hover.lines[0]}</div>
          {hover.lines.slice(1).map((l, i) => <div key={i} style={{ color: VIZ.ink2 }}>{l}</div>)}
        </ChartTooltip>
      )}
      <p style={{ color: VIZ.ink2, fontSize: '.7rem', margin: '.3rem 0 0' }}>Drag to pan · Ctrl + wheel to zoom · ◆ recovery / safety action · red outline = aborted · ○ planned, not flown</p>
    </div>
  )
}
