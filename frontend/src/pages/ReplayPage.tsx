import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { CircleMarker, Polygon, Polyline, Tooltip } from 'react-leaflet'
import type { LatLngBoundsExpression, LatLngTuple } from 'leaflet'
import { Pause, Play, Square } from 'lucide-react'
import { ApiError } from '../api/client'
import { getReplay, type ReplayDataset } from '../api/replay'
import { AppShell } from '../components/layout/AppShell'
import { MissionMap } from '../components/map/MissionMap'
import { DetectionReview, EventList, ExportPanel, ReportPanel } from '../components/replay/ReplayPanels'
import { ReplayVideo } from '../components/replay/ReplayVideo'
import { ReplayClock, formatT, gaps, interpolate } from '../lib/replaySync'
import { useAuthStore } from '../store/useAuthStore'

const COLORS = ['#38bdf8', '#f472b6', '#a3e635', '#facc15', '#fb923c', '#c084fc', '#2dd4bf', '#f87171']
const SPEEDS = [0.25, 0.5, 1, 2, 4, 8, 16]
const GEO_COLOR: Record<string, string> = { inclusion: '#22c55e', exclusion: '#ef4444', nfz: '#ef4444', no_fly: '#ef4444' }

type Tab = 'events' | 'detections' | 'report' | 'export'

export function ReplayPage() {
  const { id = '' } = useParams()
  const role = useAuthStore((s) => s.user?.role)
  const canWrite = role === 'ADMIN' || role === 'OPERATOR' || role === 'ANALYST'
  const canReview = role === 'ADMIN' || role === 'OPERATOR'
  const [ds, setDs] = useState<ReplayDataset | null>(null)
  const [err, setErr] = useState<{ message: string; code: string | null } | null>(null)
  const [t, setT] = useState(0)
  const [playing, setPlaying] = useState(false)
  const [speed, setSpeed] = useState(1)
  const [tab, setTab] = useState<Tab>('events')
  const [feedId, setFeedId] = useState<string | null>(null)
  const [syncMs, setSyncMs] = useState<number | null>(null)
  const clock = useRef<ReplayClock | null>(null)

  useEffect(() => {
    getReplay(id)
      .then((d) => {
        setDs(d)
        clock.current = new ReplayClock(d.time.duration_s)
        setFeedId(d.video.find((v) => v.segments.length)?.feed_id ?? d.video[0]?.feed_id ?? null)
      })
      .catch((e) => setErr({ message: e instanceof Error ? e.message : 'Could not load the replay', code: e instanceof ApiError ? e.code : null }))
  }, [id])

  // render loop: the clock is wall-time based; React state follows at frame rate
  useEffect(() => {
    if (!playing) return
    let h = 0
    const loop = () => {
      const c = clock.current
      if (!c) return
      setT(c.t)
      if (c.ended) {
        c.pause()
        setPlaying(false)
        return
      }
      h = requestAnimationFrame(loop)
    }
    h = requestAnimationFrame(loop)
    return () => cancelAnimationFrame(h)
  }, [playing])

  const seek = useCallback((to: number) => {
    clock.current?.seek(to)
    setT(clock.current?.t ?? to)
  }, [])
  const toggle = () => {
    const c = clock.current
    if (!c) return
    if (c.playing) c.pause()
    else c.play()
    setPlaying(c.playing)
    setT(c.t)
  }
  const stop = () => {
    clock.current?.stop()
    setPlaying(false)
    setT(0)
  }
  const changeSpeed = (s: number) => {
    clock.current?.setSpeed(s)
    setSpeed(s)
  }

  // keyboard: space = play/pause, ←/→ = ±5 s
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement)?.tagName?.match(/INPUT|SELECT|TEXTAREA/)) return
      if (e.code === 'Space') {
        e.preventDefault()
        toggle()
      } else if (e.code === 'ArrowRight') seek((clock.current?.t ?? 0) + 5)
      else if (e.code === 'ArrowLeft') seek((clock.current?.t ?? 0) - 5)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  })

  const droneNames = useMemo(() => Object.fromEntries((ds?.drones ?? []).map((d) => [d.id, d.name])), [ds])
  const color = useMemo(() => Object.fromEntries((ds?.drones ?? []).map((d, i) => [d.id, COLORS[i % COLORS.length]])), [ds])
  const bounds = useMemo<LatLngBoundsExpression | null>(() => {
    if (!ds) return null
    const pts: LatLngTuple[] = []
    Object.values(ds.tracks).forEach((tr) => tr.forEach((r) => pts.push([r[1], r[2]])))
    ds.mission.aoi?.coordinates[0].forEach(([lon, lat]) => pts.push([lat, lon]))
    if (!pts.length) return null
    const lats = pts.map((p) => p[0])
    const lons = pts.map((p) => p[1])
    return [[Math.min(...lats), Math.min(...lons)], [Math.max(...lats), Math.max(...lons)]]
  }, [ds])
  const trackGaps = useMemo(() => (ds ? Object.fromEntries(Object.entries(ds.tracks).map(([k, tr]) => [k, gaps(tr.map((r) => r[0]))])) : {}), [ds])

  if (err) {
    return (
      <AppShell title="Mission Replay">
        <div className="dm-card" role="alert" style={{ maxWidth: 560 }}>
          <strong>{err.code === 'NO_RECORDED_DATA' ? 'Nothing to replay yet' : 'Replay unavailable'}</strong>
          <p>{err.message}</p>
          <Link to="/missions">Back to missions</Link>
        </div>
      </AppShell>
    )
  }
  if (!ds) return <AppShell title="Mission Replay"><div style={{ opacity: 0.7 }}>Loading recorded mission…</div></AppShell>

  const dur = ds.time.duration_s
  const feed = ds.video.find((v) => v.feed_id === feedId) ?? null
  const source = ds.mission.data_source
  const abs = new Date(Date.parse(ds.time.t0) + t * 1000)

  return (
    <AppShell
      title={`Replay · ${ds.mission.name}`}
      fullBleed
      actions={
        <span className="dm-mono" data-testid="data-source" style={{ padding: '.15rem .5rem', borderRadius: 4, fontSize: '.75rem', background: source === 'hardware' ? '#7c2d12' : '#1e3a8a' }}>
          {String(source).toUpperCase()} DATA
        </span>
      }
    >
      <div style={{ display: 'grid', gridTemplateColumns: 'minmax(0, 1fr) 420px', gridTemplateRows: 'minmax(0, 1fr) auto', height: '100%', minHeight: 0 }}>
        {/* map */}
        <div style={{ position: 'relative', minHeight: 300 }}>
          <MissionMap showDrones={false} fitTo={bounds} fitKey={ds.mission.id}>
            {ds.mission.aoi && <Polygon positions={ds.mission.aoi.coordinates[0].map(([lon, lat]) => [lat, lon] as LatLngTuple)} pathOptions={{ color: '#94a3b8', weight: 1, dashArray: '4 4', fillOpacity: 0.05 }} />}
            {ds.geofences.map((g) => (
              <Polygon key={g.id} positions={g.geometry.coordinates[0].map(([lon, lat]) => [lat, lon] as LatLngTuple)} pathOptions={{ color: GEO_COLOR[g.type] ?? '#eab308', weight: 1.5, fillOpacity: 0.08 }}>
                <Tooltip>{g.name} ({g.type}{g.altitude_max != null ? `, ceiling ${g.altitude_max} m` : ''})</Tooltip>
              </Polygon>
            ))}
            {ds.drones.map((d) => {
              const tr = ds.tracks[d.id] ?? []
              const flown = tr.filter((r) => r[0] <= t).map((r) => [r[1], r[2]] as LatLngTuple)
              const p = interpolate(tr, t)
              return (
                <span key={d.id}>
                  <Polyline positions={tr.map((r) => [r[1], r[2]] as LatLngTuple)} pathOptions={{ color: color[d.id], weight: 1, opacity: 0.25 }} />
                  {flown.length > 1 && <Polyline positions={flown} pathOptions={{ color: color[d.id], weight: 3 }} />}
                  {p && (
                    <CircleMarker center={[p.lat, p.lon]} radius={7} pathOptions={{ color: p.stale ? '#9ca3af' : '#fff', weight: 2, fillColor: color[d.id], fillOpacity: p.stale ? 0.3 : 1, dashArray: p.stale ? '3 3' : undefined }}>
                      <Tooltip permanent direction="top" offset={[0, -8]}>
                        {d.name} {p.alt != null ? `${p.alt.toFixed(0)} m` : ''} {p.soc != null ? `${p.soc.toFixed(0)}%` : ''}
                        {p.stale ? ` · no telemetry ${p.ageS.toFixed(0)} s` : ''}
                      </Tooltip>
                    </CircleMarker>
                  )}
                </span>
              )
            })}
            {ds.detections.filter((x) => x.t <= t && x.latitude != null && x.longitude != null).map((x) => (
              <CircleMarker key={x.id} center={[x.latitude!, x.longitude!]} radius={4} pathOptions={{ color: x.review_status === 'rejected' ? '#6b7280' : '#f43f5e', fillOpacity: 0.9 }}>
                <Tooltip>{x.label} {Math.round(x.confidence * 100)}% @ {formatT(x.t)}</Tooltip>
              </CircleMarker>
            ))}
          </MissionMap>
        </div>

        {/* side panel */}
        <aside style={{ borderLeft: '1px solid var(--dm-border, #1f2937)', padding: '.6rem', overflow: 'auto', display: 'grid', alignContent: 'start', gap: '.6rem', gridRow: 'span 2' }}>
          <div style={{ display: 'grid', gap: 4 }}>
            <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
              <select className="dm-input" value={feedId ?? ''} onChange={(e) => setFeedId(e.target.value || null)} aria-label="Video feed" style={{ flex: 1 }}>
                {ds.video.length === 0 && <option value="">no recorded video</option>}
                {ds.video.map((v) => <option key={v.feed_id} value={v.feed_id}>{v.label} ({v.segments.length} segment{v.segments.length === 1 ? '' : 's'})</option>)}
              </select>
              <span className="dm-mono" title="Map/video alignment error (target ≤ 100 ms)" data-testid="sync-error" style={{ fontSize: '.7rem', color: syncMs != null && syncMs > 100 ? '#f59e0b' : '#22c55e' }}>
                {syncMs != null ? `Δ ${syncMs} ms` : ''}
              </span>
            </div>
            <ReplayVideo feed={feed} t={t} playing={playing} speed={speed} onSyncError={setSyncMs} />
          </div>
          <div role="tablist" style={{ display: 'flex', gap: 4 }}>
            {(['events', 'detections', 'report', 'export'] as Tab[]).map((k) => (
              <button key={k} role="tab" aria-selected={tab === k} type="button" className={`dm-btn ${tab === k ? 'dm-btn--primary' : ''}`} onClick={() => setTab(k)} style={{ flex: 1, textTransform: 'capitalize' }}>
                {k}
                {k === 'detections' ? ` (${ds.detections.length})` : k === 'events' ? ` (${ds.events.length})` : ''}
              </button>
            ))}
          </div>
          {tab === 'events' && <EventList events={ds.events} drones={droneNames} t={t} onSeek={seek} />}
          {tab === 'detections' && (
            <DetectionReview detections={ds.detections} drones={droneNames} t={t} canReview={canReview} onSeek={seek}
              onChanged={(did, st) => setDs((cur) => (cur ? { ...cur, detections: cur.detections.map((x) => (x.id === did ? { ...x, review_status: st } : x)) } : cur))} />
          )}
          {tab === 'report' && <ReportPanel missionId={ds.mission.id} canWrite={canWrite} />}
          {tab === 'export' && <ExportPanel ds={ds} t={t} canWrite={canWrite} defaultFeed={feedId} />}
        </aside>

        {/* transport + timeline */}
        <div style={{ borderTop: '1px solid var(--dm-border, #1f2937)', padding: '.5rem .75rem', display: 'grid', gap: '.35rem' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: '.5rem' }}>
            <button type="button" className="dm-btn dm-btn--primary" onClick={toggle} aria-label={playing ? 'Pause' : 'Play'} data-testid="play-pause">
              {playing ? <Pause size={16} /> : <Play size={16} />}
            </button>
            <button type="button" className="dm-btn" onClick={stop} aria-label="Stop" data-testid="stop">
              <Square size={16} />
            </button>
            <select className="dm-input" value={speed} onChange={(e) => changeSpeed(Number(e.target.value))} aria-label="Playback speed" data-testid="speed">
              {SPEEDS.map((s) => <option key={s} value={s}>{s}×</option>)}
            </select>
            <span className="dm-mono" data-testid="replay-time">
              {formatT(t)} / {formatT(dur)}
            </span>
            <span className="dm-mono" style={{ opacity: 0.6, fontSize: '.75rem' }}>{abs.toISOString().replace('T', ' ').slice(0, 19)} UTC</span>
          </div>
          <Timeline ds={ds} t={t} onSeek={seek} color={color} trackGaps={trackGaps} />
        </div>
      </div>
    </AppShell>
  )
}

function Timeline({ ds, t, onSeek, color, trackGaps }: { ds: ReplayDataset; t: number; onSeek: (t: number) => void; color: Record<string, string>; trackGaps: Record<string, [number, number][]> }) {
  const dur = ds.time.duration_s || 1
  const pct = (x: number) => `${(Math.max(0, Math.min(dur, x)) / dur) * 100}%`
  const ticks = ds.events.filter((e) => e.kind !== 'telemetry_gap')
  return (
    <div style={{ display: 'grid', gap: 3 }}>
      <div style={{ position: 'relative', height: 18 }} aria-label="Event timeline">
        {ticks.map((e, i) => (
          <button key={i} type="button" title={`${formatT(e.t)} ${e.message}`} onClick={() => onSeek(e.t)}
            style={{ position: 'absolute', left: pct(e.t), top: 2, width: 4, height: 14, marginLeft: -2, padding: 0, border: 0, cursor: 'pointer', background: e.severity === 'critical' ? '#ef4444' : e.severity === 'warning' ? '#f59e0b' : '#64748b' }} />
        ))}
        {ds.detections.map((d) => (
          <button key={d.id} type="button" title={`${formatT(d.t)} detection: ${d.label}`} onClick={() => onSeek(d.t)}
            style={{ position: 'absolute', left: pct(d.t), top: 0, width: 6, height: 6, marginLeft: -3, borderRadius: 3, padding: 0, border: 0, cursor: 'pointer', background: '#f43f5e' }} />
        ))}
      </div>
      {ds.drones.map((d) => (
        <div key={d.id} style={{ position: 'relative', height: 4, background: color[d.id], opacity: 0.6, borderRadius: 2 }} title={`${d.name}: telemetry coverage (gaps shaded)`}>
          {(trackGaps[d.id] ?? []).map(([a, b], i) => (
            <div key={i} style={{ position: 'absolute', left: pct(a), width: `calc(${pct(b)} - ${pct(a)})`, top: 0, bottom: 0, background: '#111827' }} />
          ))}
        </div>
      ))}
      <input type="range" min={0} max={dur} step={0.1} value={t} onChange={(e) => onSeek(Number(e.target.value))} aria-label="Scrub mission time" data-testid="scrubber" style={{ width: '100%' }} />
    </div>
  )
}
