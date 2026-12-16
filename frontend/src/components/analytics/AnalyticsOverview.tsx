import { useEffect, useMemo, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import * as api from '../../api/analytics'
import type { Battery, Coverage, Detections, Kpis, RangeQuery, Timeline } from '../../api/analytics'
import { useCan } from '../../lib/permissions'
import { BarChart } from '../charts/BarChart'
import { Gantt, type GanttBar } from '../charts/Gantt'
import { LineChart } from '../charts/LineChart'
import { VIZ, fmtBucket, fmtNum } from '../charts/theme'
import { ChartCard } from './ChartCard'
import { RangeBar } from './RangeBar'
import { defaultFilters, type Filters } from '../../lib/analyticsFilters'

const S = VIZ.series

type Loaded = { kpis: Kpis; coverage: Coverage; detections: Detections; battery: Battery; timeline: Timeline }

function SourceSplit({ by }: { by?: Record<string, number> }) {
  if (!by) return null
  const parts = Object.entries(by).filter(([, v]) => v > 0)
  if (!parts.length) return null
  const label: Record<string, string> = { hardware: 'real', simulation: 'sim', demo: 'demo' }
  return <span style={{ fontSize: '.68rem', color: VIZ.ink2 }}>{parts.map(([k, v]) => `${fmtNum(v)} ${label[k] ?? k}`).join(' · ')}</span>
}

function Tile({ label, value, sub, title, testId }: { label: string; value: string; sub?: React.ReactNode; title?: string; testId?: string }) {
  return (
    <div title={title} data-testid={testId} style={{ background: VIZ.surface, borderRadius: 8, padding: '.75rem .9rem', display: 'grid', gap: '.15rem', minWidth: 0 }}>
      <span style={{ fontSize: '.68rem', letterSpacing: '.06em', textTransform: 'uppercase', color: VIZ.ink2 }}>{label}</span>
      <strong style={{ fontSize: '1.5rem', color: VIZ.ink, fontVariantNumeric: 'tabular-nums' }}>{value}</strong>
      {sub}
    </div>
  )
}

const table = (head: string[], rows: (string | number | null)[][]) => (
  <table className="dm-data-table">
    <thead><tr>{head.map((h) => <th key={h}>{h}</th>)}</tr></thead>
    <tbody>{rows.map((r, i) => <tr key={i}>{r.map((c, j) => <td key={j} className={typeof c === 'number' ? 'dm-mono' : undefined}>{c ?? '—'}</td>)}</tr>)}</tbody>
  </table>
)

export function AnalyticsOverview() {
  const [filters, setFilters] = useState<Filters>(defaultFilters)
  const [data, setData] = useState<Loaded | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [bucketSel, setBucketSel] = useState<string | null>(null)
  const [droneSel, setDroneSel] = useState('')
  const canExport = useCan('analytics.export')
  const navigate = useNavigate()

  const q: RangeQuery = useMemo(() => ({ start: filters.range.start, end: filters.range.end, bucket: filters.bucket, source: filters.source }), [filters])

  useEffect(() => {
    let cancelled = false
    Promise.all([api.getKpis(q), api.getCoverage(q), api.getDetections(q), api.getBattery(q), api.getTimeline(q)])
      .then(([kpis, coverage, detections, battery, timeline]) => {
        if (cancelled) return
        setData({ kpis, coverage, detections, battery, timeline })
        setError(null)
      })
      .catch((e) => !cancelled && setError(e instanceof Error ? e.message : 'Failed to load analytics'))
      .finally(() => !cancelled && setLoading(false))
    return () => {
      cancelled = true
    }
  }, [q])

  const exp = (chart: api.Chart) => (canExport ? () => api.exportCsv(chart, q) : undefined)
  const k = data?.kpis
  const bucket = filters.bucket

  return (
    <div style={{ display: 'grid', gap: '1rem' }} aria-busy={loading}>
      <RangeBar
        value={filters}
        onChange={(f) => {
          setLoading(true)
          setBucketSel(null)
          setFilters(f)
        }}
      />
      {error && <p className="dm-error" role="alert">{error}</p>}
      {data && (
        <p style={{ margin: 0, fontSize: '.72rem', color: VIZ.ink2 }}>
          {new Date(data.kpis.range.start).toLocaleDateString()} – {new Date(data.kpis.range.end).toLocaleDateString()} · buckets by {data.kpis.range.bucket} in {data.kpis.range.timezone} · source: {data.kpis.range.source}
          {loading ? ' · refreshing…' : ''}
        </p>
      )}

      {k && (
        <section aria-label="Key indicators" style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(11rem, 1fr))', gap: '.6rem' }} data-testid="kpi-tiles">
          <Tile testId="kpi-missions" label="Missions" value={fmtNum(k.total_missions.value)} sub={<SourceSplit by={k.total_missions.by_source} />} />
          <Tile testId="kpi-completed" label="Completed" value={fmtNum(k.completed_missions.value)} sub={<SourceSplit by={k.completed_missions.by_source} />} />
          <Tile testId="kpi-failed" label="Aborted" value={fmtNum(k.failed_missions.value)} title={k.failed_missions.definition} sub={<SourceSplit by={k.failed_missions.by_source} />} />
          <Tile testId="kpi-hours" label="Flight hours" value={k.flight_hours.available ? fmtNum(k.flight_hours.value, 2) : 'No data'} title={k.flight_hours.definition} sub={<SourceSplit by={k.flight_hours.by_source} />} />
          <Tile testId="kpi-distance" label="Distance (km)" value={k.distance_km.available ? fmtNum(k.distance_km.value, 2) : 'No data'} title={k.distance_km.definition} />
          <Tile testId="kpi-active" label="Drones active / registered" value={`${k.drones_active.value} / ${k.drones_registered.value}`} title={k.drones_active.definition} sub={<SourceSplit by={k.drones_registered.by_source} />} />
          <Tile testId="kpi-detections" label="Detections" value={fmtNum(k.detections.value)} sub={<span style={{ fontSize: '.68rem', color: VIZ.ink2 }}>{k.detections.by_review.accepted} accepted · {k.detections.by_review.rejected} rejected · {k.detections.by_review.pending} pending</span>} />
          <Tile
            testId="kpi-precision"
            label="Reviewed precision"
            value={k.detection_accuracy.available && k.detection_accuracy.precision != null ? `${fmtNum(k.detection_accuracy.precision * 100, 1)} %` : 'Not reviewed'}
            title={k.detection_accuracy.definition}
            sub={<span style={{ fontSize: '.68rem', color: VIZ.ink2 }}>from {k.detection_accuracy.reviewed} reviewed · recall n/a</span>}
          />
          <Tile testId="kpi-battery" label="Avg charge now" value={k.battery_health.available && k.battery_health.average_charge_pct != null ? `${fmtNum(k.battery_health.average_charge_pct, 1)} %` : 'No data'} title={k.battery_health.definition} sub={<span style={{ fontSize: '.68rem', color: VIZ.ink2 }}>{k.battery_health.low_battery_events} low-battery events · {fmtNum(k.battery_health.average_cycles, 1)} avg cycles</span>} />
        </section>
      )}

      {data && (
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(min(100%, 30rem), 1fr))', gap: '1rem' }}>
          <ChartCard
            testId="chart-coverage"
            title={`Area covered · ${fmtNum(data.coverage.total_km2, 3)} km² total`}
            definition={`${data.coverage.definition}.${data.coverage.missions_without_area ? ` ${data.coverage.missions_without_area} completed mission(s) had no AOI area.` : ''} Click a bar to list its missions.`}
            onExport={exp('coverage')}
            table={table(['Bucket', 'Area km²', 'Cumulative km²', 'Missions'], data.coverage.buckets.map((b) => [fmtBucket(b.bucket, bucket), b.area_km2, b.cumulative_km2, b.missions]))}
          >
            <BarChart
              testId="coverage"
              ariaLabel="Area covered per bucket"
              unit="km²"
              data={data.coverage.buckets.map((b) => ({ id: b.bucket, label: fmtBucket(b.bucket, bucket), title: `${fmtBucket(b.bucket, bucket)} · ${b.missions} mission(s) · cumulative ${fmtNum(b.cumulative_km2, 3)} km²`, values: { area: b.area_km2 } }))}
              series={[{ key: 'area', label: 'Area', color: S[0] }]}
              selectedId={bucketSel}
              onSelect={(d) => setBucketSel(bucketSel === d.id ? null : d.id)}
            />
            {bucketSel && (
              <div data-testid="coverage-drilldown" style={{ fontSize: '.8rem' }}>
                <strong>Missions completed in {fmtBucket(bucketSel, bucket)}</strong>
                <ul style={{ margin: '.3rem 0 0', paddingLeft: '1.1rem' }}>
                  {(data.coverage.buckets.find((b) => b.bucket === bucketSel)?.mission_ids ?? []).map((id) => {
                    const m = data.coverage.missions.find((x) => x.mission_id === id)
                    return (
                      <li key={id}>
                        <Link to={`/missions/${id}/replay`} style={{ color: S[0] }}>{m?.name ?? id}</Link> · {fmtNum(m?.area_km2, 4)} km² · {m?.source}
                      </li>
                    )
                  })}
                  {!data.coverage.buckets.find((b) => b.bucket === bucketSel)?.mission_ids.length && <li>None</li>}
                </ul>
              </div>
            )}
            {data.coverage.drones.length > 0 && (
              <details style={{ fontSize: '.78rem' }}>
                <summary style={{ cursor: 'pointer', color: VIZ.ink2 }}>Per drone (CBBA share)</summary>
                {table(['Drone', 'Source', 'Area km²', 'Missions'], data.coverage.drones.map((d) => [d.name ?? d.drone_id, d.source, d.area_km2, d.missions]))}
              </details>
            )}
          </ChartCard>

          <ChartCard
            testId="chart-detections"
            title={`Detections by class · ${data.detections.total}`}
            definition={data.detections.definition}
            onExport={exp('detections')}
            table={table(['Class', 'Total', 'Accepted', 'Rejected', 'Pending', 'Reviewed precision', 'Mean confidence'], data.detections.by_label.map((b) => [b.label, b.count, b.accepted, b.rejected, b.pending, b.reviewed_precision == null ? 'not reviewed' : `${fmtNum(b.reviewed_precision * 100, 1)} %`, b.mean_confidence]))}
          >
            {data.detections.total === 0 ? (
              <p style={{ color: VIZ.ink2, fontSize: '.85rem' }}>No detections in this range.</p>
            ) : (
              <BarChart
                testId="detections"
                ariaLabel="Detections by class and review state"
                data={data.detections.by_label.map((b) => ({ id: b.label, label: b.label, title: `${b.label} · reviewed precision ${b.reviewed_precision == null ? 'n/a' : `${fmtNum(b.reviewed_precision * 100, 1)} %`}`, values: { accepted: b.accepted, rejected: b.rejected, pending: b.pending } }))}
                series={[{ key: 'accepted', label: 'Accepted', color: S[0] }, { key: 'rejected', label: 'Rejected', color: S[1] }, { key: 'pending', label: 'Not reviewed', color: S[2] }]}
              />
            )}
            {data.detections.models.length > 0 && (
              <details style={{ fontSize: '.78rem' }}>
                <summary style={{ cursor: 'pointer', color: VIZ.ink2 }}>By model</summary>
                {table(['Model', 'Detections', 'Reviewed', 'Precision', 'Recall'], data.detections.models.map((m) => [m.model, m.detections, m.reviewed, m.reviewed_precision == null ? 'n/a' : `${fmtNum(m.reviewed_precision * 100, 1)} %`, 'n/a']))}
              </details>
            )}
            {data.detections.total > 0 && (
              <details style={{ fontSize: '.78rem' }}>
                <summary style={{ cursor: 'pointer', color: VIZ.ink2 }}>Model confidence distribution (not accuracy)</summary>
                <BarChart
                  ariaLabel="Confidence histogram"
                  height={150}
                  data={data.detections.confidence_histogram.map((h) => ({ id: String(h.from), label: h.from.toFixed(1), title: `confidence ${h.from.toFixed(1)}–${h.to.toFixed(1)}`, values: { n: h.count } }))}
                  series={[{ key: 'n', label: 'Detections', color: S[0] }]}
                />
              </details>
            )}
          </ChartCard>

          <ChartCard
            testId="chart-battery"
            title="Battery (state of charge)"
            definition={data.battery.definition}
            onExport={exp('battery')}
            table={table(['Drone', 'Source', 'Used %', 'Charged %', 'Min %', 'Airborne h', '%/h', 'Cycles', 'Now %'], data.battery.drones.map((d) => [d.name, d.source, d.used_pct, d.charged_pct, d.min_pct, d.airborne_h, d.used_pct_per_hour, d.cycles, d.current_pct]))}
          >
            {data.battery.series.length === 0 ? (
              <p style={{ color: VIZ.ink2, fontSize: '.85rem' }}>No battery telemetry in this range.</p>
            ) : (
              <>
                <label className="dm-field" style={{ gridAutoFlow: 'column', justifyContent: 'start', alignItems: 'center', fontSize: '.75rem' }}>
                  <span>Compare drone</span>
                  <select className="dm-input" value={droneSel} onChange={(e) => setDroneSel(e.target.value)} aria-label="Compare drone">
                    <option value="">Fleet average only</option>
                    {data.battery.series.map((s) => <option key={s.drone_id} value={s.drone_id}>{s.name} ({s.source})</option>)}
                  </select>
                </label>
                <LineChart
                  testId="battery"
                  ariaLabel="Average state of charge per bucket"
                  unit="%"
                  yMax={100}
                  labels={data.battery.buckets.map((b) => fmtBucket(b, bucket))}
                  series={[
                    { key: 'avg', label: 'Fleet average', color: S[0], values: data.battery.average_pct },
                    ...data.battery.series.filter((s) => s.drone_id === droneSel).map((s) => ({ key: s.drone_id, label: s.name, color: S[1], values: s.values })),
                  ]}
                />
              </>
            )}
            {data.battery.low_battery_events.length > 0 && (
              <details style={{ fontSize: '.78rem' }}>
                <summary style={{ cursor: 'pointer', color: VIZ.ink2 }}>Low-battery & recovery events ({data.battery.low_battery_events.length})</summary>
                {table(['When', 'Event'], data.battery.low_battery_events.map((e) => [new Date(e.occurred_at).toLocaleString(), e.message]))}
              </details>
            )}
          </ChartCard>
        </div>
      )}

      {data && (
        <ChartCard
          testId="chart-timeline"
          title="Mission timeline"
          definition={data.timeline.definition}
          onExport={exp('timeline')}
          table={table(['Name', 'Kind', 'Status', 'Source', 'Start', 'End', 'Drones'], data.timeline.bars.map((b) => [b.name, b.kind, b.status, b.source, b.start ? new Date(b.start).toLocaleString() : null, b.end ? new Date(b.end).toLocaleString() : null, b.drones.map((d) => d.name).join(', ')]))}
        >
          <Gantt
            testId="gantt"
            domain={[Date.parse(data.timeline.range.start), Date.parse(data.timeline.range.end)]}
            legend={[{ label: 'Mission', color: S[0] }, { label: 'Simulation run', color: S[2] }]}
            bars={data.timeline.bars.filter((b) => b.start).map((b): GanttBar => ({
              id: `${b.kind}-${b.id}`,
              row: b.name,
              label: b.name,
              start: Date.parse(b.start as string),
              end: Date.parse((b.end ?? b.start) as string),
              color: b.kind === 'mission' ? S[0] : S[2],
              planned: b.planned_only,
              status: b.status,
              detail: [`${b.kind === 'mission' ? 'Mission' : 'Simulation run'} · ${b.status} · ${b.source}`, `${b.start ? new Date(b.start).toLocaleString() : ''} → ${b.end ? new Date(b.end).toLocaleString() : 'now'}`, b.drones.length ? `Drones: ${b.drones.map((d) => d.name).join(', ')}` : 'No drones assigned', 'Click to open'],
              onClick: () => navigate(`/missions/${b.mission_id}/replay`),
            }))}
            markers={data.timeline.recovery_markers.map((mk) => ({
              id: mk.id,
              row: data.timeline.bars.find((b) => b.kind === 'mission' && b.mission_id === mk.mission_id)?.name ?? null,
              at: Date.parse(mk.at),
              label: `${mk.kind.replace(/_/g, ' ')}: ${mk.message}`,
            }))}
          />
        </ChartCard>
      )}
    </div>
  )
}
