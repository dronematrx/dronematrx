import { useEffect } from 'react'
import { Link } from 'react-router-dom'
import { AppShell } from '../components/layout/AppShell'
import { StatusPill } from '../components/ui/StatusPill'
import { useMissionStore } from '../store/useMissionStore'
import { REPLAYABLE } from '../lib/replaySync'
import { AoiThumbnail } from './MissionsPage'

/** Reports hub: every flown mission, with a way into replay, reports and clip export. */
export function ReportsPage() {
  const { missions, missionsLoading, missionsError, fetchMissions } = useMissionStore()
  useEffect(() => {
    fetchMissions()
  }, [fetchMissions])
  const flown = missions.filter((m) => REPLAYABLE.includes(m.status))
  return (
    <AppShell title="Replay & Reports">
      {missionsError && <p className="dm-error">{missionsError}</p>}
      {missionsLoading && !missions.length && <p style={{ opacity: 0.7 }}>Loading missions…</p>}
      {!missionsLoading && !flown.length && <p style={{ opacity: 0.7 }}>No mission has flown yet. Missions appear here once they become active.</p>}
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(260px, 1fr))', gap: 'var(--dm-space-md)' }}>
        {flown.map((m) => (
          <div key={m.id} className="dm-card" style={{ display: 'grid', gap: '.5rem' }} data-testid="report-mission">
            <div style={{ display: 'flex', gap: '.6rem', alignItems: 'center' }}>
              <AoiThumbnail mission={m} />
              <div style={{ minWidth: 0 }}>
                <strong>{m.name}</strong>
                <div className="dm-mono" style={{ fontSize: '.72rem', opacity: 0.85 }}>
                  {m.execution_mode === 'simulation' ? 'SIMULATION' : 'LIVE'} · {new Date(m.created_at).toLocaleDateString()}
                </div>
              </div>
              <span style={{ marginLeft: 'auto' }}>
                <StatusPill label={m.status} />
              </span>
            </div>
            <Link className="dm-btn dm-btn--primary" to={`/missions/${m.id}/replay`} style={{ textAlign: 'center' }}>
              Open replay, reports &amp; exports
            </Link>
          </div>
        ))}
      </div>
    </AppShell>
  )
}
