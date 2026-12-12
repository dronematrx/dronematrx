import { useCallback, useEffect, useRef, useState } from 'react'
import { ApiError } from '../../api/client'
import { reviewDetection } from '../../api/missionControl'
import {
  REPORT_SECTIONS,
  cancelExport,
  createExport,
  createReport,
  exportLink,
  getExport,
  getReport,
  listExports,
  listReports,
  reportLink,
  type MediaExport,
  type MissionReport,
  type ReplayDataset,
  type ReplayDetection,
  type ReplayEvent,
} from '../../api/replay'
import { formatT } from '../../lib/replaySync'

const SEV_COLOR: Record<string, string> = { info: 'var(--dm-slate-400, #94a3b8)', warning: '#f59e0b', critical: '#ef4444' }

const errText = (e: unknown) => (e instanceof ApiError || e instanceof Error ? e.message : 'Something went wrong')

/** Poll a job until it reaches a terminal state. */
function usePoll<T extends { id: string; status: string }>(fetcher: (id: string) => Promise<T>, onUpdate: (j: T) => void) {
  const timers = useRef(new Map<string, number>())
  useEffect(() => () => timers.current.forEach((h) => window.clearTimeout(h)), [])
  return useCallback(
    (id: string) => {
      const tick = async () => {
        try {
          const j = await fetcher(id)
          onUpdate(j)
          if (j.status === 'queued' || j.status === 'running') timers.current.set(id, window.setTimeout(tick, 800))
        } catch {
          timers.current.set(id, window.setTimeout(tick, 2000))
        }
      }
      void tick()
    },
    [fetcher, onUpdate],
  )
}

function Progress({ value, label }: { value: number; label?: string | null }) {
  return (
    <div>
      <div style={{ height: 6, background: 'var(--dm-surface-inset)', borderRadius: 3, overflow: 'hidden' }}>
        <div style={{ width: `${value}%`, height: '100%', background: 'var(--dm-accent, #38bdf8)', transition: 'width .3s' }} />
      </div>
      <div className="dm-mono" style={{ fontSize: '.7rem', opacity: 0.75, marginTop: 2 }}>
        {value}% {label ?? ''}
      </div>
    </div>
  )
}

async function openLink(get: () => Promise<{ url: string }>, setErr: (s: string | null) => void) {
  try {
    const l = await get()
    window.open(l.url, '_blank', 'noopener')
  } catch (e) {
    setErr(errText(e))
  }
}

// ------------------------------------------------------------------ events

export function EventList({ events, drones, t, onSeek }: { events: ReplayEvent[]; drones: Record<string, string>; t: number; onSeek: (t: number) => void }) {
  const [cat, setCat] = useState('all')
  const cats = ['all', ...Array.from(new Set(events.map((e) => e.category)))]
  const shown = events.filter((e) => cat === 'all' || e.category === cat)
  const activeRef = useRef<HTMLButtonElement>(null)
  return (
    <div style={{ display: 'grid', gap: '.4rem', minHeight: 0 }}>
      <select value={cat} onChange={(e) => setCat(e.target.value)} aria-label="Event category" className="dm-input">
        {cats.map((c) => (
          <option key={c}>{c}</option>
        ))}
      </select>
      <div style={{ overflow: 'auto', maxHeight: 360, display: 'grid', gap: 2 }} data-testid="event-list">
        {shown.length === 0 && <div style={{ opacity: 0.6, fontSize: '.8rem' }}>No events recorded.</div>}
        {shown.map((e, i) => {
          const past = e.t <= t
          return (
            <button
              key={i}
              ref={past ? activeRef : undefined}
              type="button"
              onClick={() => onSeek(e.t)}
              style={{ textAlign: 'left', display: 'grid', gridTemplateColumns: '3.4rem 1fr', gap: '.4rem', padding: '.3rem .4rem', border: 0, borderLeft: `3px solid ${SEV_COLOR[e.severity]}`, background: past ? 'var(--dm-surface-inset)' : 'transparent', color: 'inherit', cursor: 'pointer', opacity: past ? 1 : 0.6, fontSize: '.78rem' }}
            >
              <span className="dm-mono">{formatT(e.t)}</span>
              <span>
                {e.drone_id && <strong>{drones[e.drone_id] ?? 'drone'} · </strong>}
                {e.message}
                {e.derived && <em style={{ opacity: 0.6 }}> (derived)</em>}
              </span>
            </button>
          )
        })}
      </div>
    </div>
  )
}

// ------------------------------------------------------------------ detections

export function DetectionReview({ detections, drones, t, canReview, onSeek, onChanged }: {
  detections: ReplayDetection[]
  drones: Record<string, string>
  t: number
  canReview: boolean
  onSeek: (t: number) => void
  onChanged: (id: string, status: string) => void
}) {
  const [err, setErr] = useState<string | null>(null)
  const review = async (d: ReplayDetection, decision: 'accepted' | 'rejected') => {
    try {
      await reviewDetection(d.id, decision, decision === 'rejected' ? 'Rejected during mission replay' : undefined)
      onChanged(d.id, decision)
    } catch (e) {
      setErr(errText(e))
    }
  }
  return (
    <div style={{ display: 'grid', gap: '.4rem' }}>
      {err && <div role="alert" style={{ color: '#ef4444', fontSize: '.8rem' }}>{err}</div>}
      {detections.length === 0 && <div style={{ opacity: 0.6, fontSize: '.8rem' }}>No detections were recorded for this mission.</div>}
      <div style={{ overflow: 'auto', maxHeight: 400, display: 'grid', gap: 4 }} data-testid="detection-list">
        {detections.map((d) => (
          <div key={d.id} className="dm-card" style={{ padding: '.45rem', opacity: d.t <= t ? 1 : 0.55, fontSize: '.78rem', display: 'grid', gap: 4 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', gap: '.4rem' }}>
              <button type="button" onClick={() => onSeek(d.t)} className="dm-btn" style={{ padding: '0 .4rem' }}>
                {formatT(d.t)}
              </button>
              <strong>{d.label}</strong>
              <span className="dm-mono">{Math.round(d.confidence * 100)}%</span>
            </div>
            <div style={{ opacity: 0.75 }}>
              {d.drone_id ? drones[d.drone_id] ?? 'drone' : 'unknown drone'} · {d.provider} ·{' '}
              {d.latitude != null && d.longitude != null ? `${d.latitude.toFixed(5)}, ${d.longitude.toFixed(5)}` : 'no location'}
            </div>
            <div style={{ display: 'flex', gap: '.3rem', alignItems: 'center' }}>
              <span className="dm-mono" style={{ fontSize: '.7rem', textTransform: 'uppercase' }}>{d.review_status}</span>
              {canReview && d.review_status === 'pending' && (
                <>
                  <button type="button" className="dm-btn" onClick={() => review(d, 'accepted')}>Accept</button>
                  <button type="button" className="dm-btn" onClick={() => review(d, 'rejected')}>Reject</button>
                </>
              )}
            </div>
          </div>
        ))}
      </div>
    </div>
  )
}

// ------------------------------------------------------------------ reports

export function ReportPanel({ missionId, canWrite }: { missionId: string; canWrite: boolean }) {
  const [reports, setReports] = useState<MissionReport[]>([])
  const [sections, setSections] = useState<string[]>([...REPORT_SECTIONS])
  const [err, setErr] = useState<string | null>(null)
  const upsert = useCallback((r: MissionReport) => setReports((rs) => [r, ...rs.filter((x) => x.id !== r.id)].sort((a, b) => (b.created_at ?? '').localeCompare(a.created_at ?? ''))), [])
  const poll = usePoll(getReport, upsert)
  useEffect(() => {
    listReports(missionId)
      .then((rs) => {
        setReports(rs)
        rs.filter((r) => r.status === 'queued' || r.status === 'running').forEach((r) => poll(r.id))
      })
      .catch((e) => setErr(errText(e)))
  }, [missionId, poll])

  const generate = async () => {
    setErr(null)
    try {
      const r = await createReport(missionId, sections)
      upsert(r)
      poll(r.id)
    } catch (e) {
      setErr(errText(e))
    }
  }
  return (
    <div style={{ display: 'grid', gap: '.5rem', fontSize: '.8rem' }}>
      {canWrite && (
        <fieldset style={{ border: '1px solid var(--dm-border, #334155)', borderRadius: 6, padding: '.4rem .6rem' }}>
          <legend>Sections</legend>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: '.6rem' }}>
            {REPORT_SECTIONS.map((s) => (
              <label key={s} style={{ display: 'flex', gap: 4, alignItems: 'center' }}>
                <input type="checkbox" checked={sections.includes(s)} onChange={(e) => setSections((xs) => (e.target.checked ? [...xs, s] : xs.filter((x) => x !== s)))} />
                {s}
              </label>
            ))}
          </div>
          <button type="button" className="dm-btn dm-btn--primary" style={{ marginTop: '.4rem' }} disabled={!sections.length} onClick={generate} data-testid="generate-report">
            Generate report (PDF + JSON + CSV)
          </button>
        </fieldset>
      )}
      {err && <div role="alert" style={{ color: '#ef4444' }}>{err}</div>}
      {reports.length === 0 && <div style={{ opacity: 0.6 }}>No reports yet.</div>}
      {reports.map((r) => (
        <div key={r.id} className="dm-card" style={{ padding: '.5rem', display: 'grid', gap: 4 }} data-testid="report-row">
          <div style={{ display: 'flex', justifyContent: 'space-between' }}>
            <span className="dm-mono">{r.created_at ? new Date(r.created_at).toLocaleString() : ''}</span>
            <strong style={{ textTransform: 'uppercase' }}>{r.status}</strong>
          </div>
          {(r.status === 'queued' || r.status === 'running') && <Progress value={r.progress} label={r.stage} />}
          {r.error && <div style={{ color: '#ef4444' }}>{r.error}</div>}
          {r.status === 'completed' && (
            <>
              <div style={{ opacity: 0.7 }}>
                {r.data_source?.toUpperCase()} data · generated in {((r.generation_ms ?? 0) / 1000).toFixed(1)} s
              </div>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
                {Object.keys(r.artifacts).map((a) => (
                  <button key={a} type="button" className="dm-btn" disabled={!canWrite} title={canWrite ? 'Download via a signed link (valid 7 days)' : 'Your role cannot issue download links'}
                    onClick={() => openLink(() => reportLink(r.id, a), setErr)}>
                    {a}
                  </button>
                ))}
              </div>
            </>
          )}
        </div>
      ))}
    </div>
  )
}

// ------------------------------------------------------------------ clip / snapshot export

export function ExportPanel({ ds, t, canWrite, defaultFeed }: { ds: ReplayDataset; t: number; canWrite: boolean; defaultFeed: string | null }) {
  const [exports, setExports] = useState<MediaExport[]>([])
  const [feedSel, setFeed] = useState<string | null>(null)
  const feed = feedSel ?? defaultFeed ?? ds.video[0]?.feed_id ?? ''
  const [pip, setPip] = useState<string>('')
  const [pos, setPos] = useState('top-right')
  const [dur, setDur] = useState(30)
  const [err, setErr] = useState<string | null>(null)
  const upsert = useCallback((x: MediaExport) => setExports((xs) => [x, ...xs.filter((y) => y.id !== x.id)]), [])
  const poll = usePoll(getExport, upsert)
  useEffect(() => {
    listExports(ds.mission.id)
      .then((xs) => {
        setExports(xs)
        xs.filter((x) => x.status === 'queued' || x.status === 'running').forEach((x) => poll(x.id))
      })
      .catch((e) => setErr(errText(e)))
  }, [ds.mission.id, poll])

  const go = async (kind: 'clip' | 'snapshot') => {
    setErr(null)
    try {
      const x = await createExport(ds.mission.id, { kind, t: Math.round(t * 10) / 10, duration_s: kind === 'clip' ? dur : undefined, feed_id: feed, pip_feed_id: pip || null, pip_position: pos })
      upsert(x)
      poll(x.id)
    } catch (e) {
      setErr(errText(e))
    }
  }
  if (!ds.video.length) return <div style={{ opacity: 0.6, fontSize: '.8rem' }}>No video feeds were recorded for this mission, so there is nothing to export.</div>
  return (
    <div style={{ display: 'grid', gap: '.5rem', fontSize: '.8rem' }}>
      {canWrite && (
        <div style={{ display: 'grid', gap: '.35rem' }}>
          <label>
            Main feed{' '}
            <select className="dm-input" value={feed} onChange={(e) => setFeed(e.target.value)}>
              {ds.video.map((v) => <option key={v.feed_id} value={v.feed_id}>{v.label}</option>)}
            </select>
          </label>
          <label>
            Picture-in-picture{' '}
            <select className="dm-input" value={pip} onChange={(e) => setPip(e.target.value)}>
              <option value="">none</option>
              {ds.video.filter((v) => v.feed_id !== feed).map((v) => <option key={v.feed_id} value={v.feed_id}>{v.label}</option>)}
            </select>{' '}
            <select className="dm-input" value={pos} onChange={(e) => setPos(e.target.value)} disabled={!pip} aria-label="Inset position">
              {['top-right', 'top-left', 'bottom-right', 'bottom-left'].map((p) => <option key={p}>{p}</option>)}
            </select>
          </label>
          <label>
            Clip length (s) <input className="dm-input" type="number" min={1} max={600} value={dur} onChange={(e) => setDur(Number(e.target.value))} style={{ width: 80 }} />
          </label>
          <div style={{ display: 'flex', gap: 6 }}>
            <button type="button" className="dm-btn dm-btn--primary" onClick={() => go('clip')} disabled={!feed} data-testid="export-clip">
              Export MP4 from {formatT(t)}
            </button>
            <button type="button" className="dm-btn" onClick={() => go('snapshot')} disabled={!feed} data-testid="export-snapshot">
              PNG snapshot at {formatT(t)}
            </button>
          </div>
        </div>
      )}
      {err && <div role="alert" style={{ color: '#ef4444' }}>{err}</div>}
      {exports.map((x) => (
        <div key={x.id} className="dm-card" style={{ padding: '.5rem', display: 'grid', gap: 4 }} data-testid="export-row">
          <div style={{ display: 'flex', justifyContent: 'space-between' }}>
            <span>{x.kind === 'clip' ? `Clip ${formatT(x.params.t)} +${x.params.duration_s}s` : `Snapshot ${formatT(x.params.t)}`}</span>
            <strong style={{ textTransform: 'uppercase' }}>{x.status}</strong>
          </div>
          {(x.status === 'queued' || x.status === 'running') && (
            <>
              <Progress value={x.progress} />
              {canWrite && <button type="button" className="dm-btn" onClick={() => cancelExport(x.id).then(upsert).catch((e) => setErr(errText(e)))}>Cancel</button>}
            </>
          )}
          {x.error && <div style={{ color: '#ef4444' }}>{x.error}</div>}
          {x.result?.missing?.map((m) => <div key={m} style={{ color: '#f59e0b' }}>Missing: {m}</div>)}
          {x.status === 'completed' && canWrite && (
            <button type="button" className="dm-btn" onClick={() => openLink(() => exportLink(x.id), setErr)}>
              Download {x.filename} ({((x.size_bytes ?? 0) / 1e6).toFixed(1)} MB)
            </button>
          )}
        </div>
      ))}
    </div>
  )
}
