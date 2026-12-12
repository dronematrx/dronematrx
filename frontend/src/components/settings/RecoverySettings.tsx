import { useCallback, useEffect, useMemo, useState } from 'react'
import { useMapEvents } from 'react-leaflet'
import type { LatLngBoundsExpression } from 'leaflet'
import * as geofencesApi from '../../api/geofences'
import * as api from '../../api/safety'
import type { LandingSite, NearestSite, RecoveryPolicy } from '../../api/safety'
import type { Geofence } from '../../api/types'
import { useAuthStore } from '../../store/useAuthStore'
import { AppShell } from '../layout/AppShell'
import { GeofenceLayers } from '../map/GeofenceLayers'
import { LandingSiteLayer } from '../map/LandingSiteLayer'
import { MissionMap } from '../map/MissionMap'
import { SettingsTabs } from './SettingsTabs'

const msg = (e: unknown) => (e instanceof Error ? e.message : 'Request failed')
const blank = { name: '', safety_class: 'primary' as LandingSite['safety_class'], availability: 'available' as LandingSite['availability'], notes: '' }

function ClickToPlace({ active, onPick }: { active: boolean; onPick: (lat: number, lon: number) => void }) {
  useMapEvents({ click: (e) => active && onPick(e.latlng.lat, e.latlng.lng) })
  return null
}

export function RecoverySettings() {
  const role = useAuthStore((s) => s.user?.role)
  const canEdit = role === 'ADMIN' || role === 'OPERATOR'
  const isAdmin = role === 'ADMIN'
  const [sites, setSites] = useState<LandingSite[]>([])
  const [zones, setZones] = useState<Geofence[]>([])
  const [policy, setPolicy] = useState<RecoveryPolicy | null>(null)
  const [draft, setDraft] = useState<Partial<RecoveryPolicy>>({})
  const [err, setErr] = useState<string | null>(null)
  const [note, setNote] = useState<string | null>(null)
  const [placing, setPlacing] = useState(false)
  const [form, setForm] = useState(blank)
  const [selected, setSelected] = useState<string | null>(null)
  const [probe, setProbe] = useState<{ lat: number; lon: number; battery: number } | null>(null)
  const [probeResult, setProbeResult] = useState<NearestSite | null>(null)

  const load = useCallback(() => {
    api.listSites().then(setSites).catch((e) => setErr(msg(e)))
    api.getPolicy().then((p) => { setPolicy(p); setDraft({}) }).catch((e) => setErr(msg(e)))
  }, [])
  useEffect(() => {
    load()
    geofencesApi.listGeofences().then(setZones).catch(() => undefined)
  }, [load])

  const bounds = useMemo<LatLngBoundsExpression | null>(() => {
    if (!sites.length) return null
    const la = sites.map((s) => s.latitude)
    const lo = sites.map((s) => s.longitude)
    return [[Math.min(...la) - 0.002, Math.min(...lo) - 0.002], [Math.max(...la) + 0.002, Math.max(...lo) + 0.002]]
  }, [sites])

  const run = async (fn: () => Promise<unknown>, ok?: string) => {
    setErr(null)
    try {
      await fn()
      if (ok) setNote(ok)
      load()
    } catch (e) {
      setErr(msg(e))
    }
  }

  const onMapPick = (lat: number, lon: number) => {
    if (placing) {
      if (!form.name.trim()) return setErr('Name the site before placing it')
      setPlacing(false)
      void run(() => api.createSite({ ...form, name: form.name.trim(), latitude: lat, longitude: lon, notes: form.notes || null }), `Added ${form.name}`).then(() => setForm(blank))
    }
  }

  const testNearest = async (lat: number, lon: number, battery: number) => {
    setProbe({ lat, lon, battery })
    try {
      setProbeResult(await api.nearestSite(lat, lon, battery))
    } catch (e) {
      setErr(msg(e))
    }
  }

  const P = { ...policy, ...draft } as RecoveryPolicy
  const field = (k: keyof RecoveryPolicy, label: string, min: number, max: number, step = 1) => (
    <label className="dm-field" key={k}>
      <span>{label}</span>
      <input className="dm-input" type="number" min={min} max={max} step={step} disabled={!isAdmin} value={P[k] as number} onChange={(e) => setDraft((d) => ({ ...d, [k]: Number(e.target.value) }))} />
    </label>
  )

  return (
    <AppShell title="Settings" fullBleed actions={<SettingsTabs />}>
      <div className="dm-two-col" style={{ display: 'grid', gridTemplateColumns: 'minmax(340px, 460px) 1fr', height: '100%', minHeight: 0 }}>
        <section className="dm-wizard-panel" aria-label="Safe landing and recovery" style={{ overflow: 'auto' }}>
          <h2 style={{ margin: 0, fontSize: '1.2rem', textTransform: 'uppercase', letterSpacing: '.06em' }}>Safe Landing &amp; Recovery</h2>
          {err && <p className="dm-error" role="alert">{err}</p>}
          {note && <p role="status" style={{ fontSize: '.8rem', margin: 0 }}>{note}</p>}

          {policy && (
            <fieldset className="dm-card" style={{ display: 'grid', gap: 6, fontSize: '.8rem' }} data-testid="recovery-policy">
              <legend>Recovery policy {isAdmin ? '' : '(admin only)'}</legend>
              <label className="dm-field">
                <span>Geofence breach (after grace)</span>
                <select className="dm-input" disabled={!isAdmin} value={P.geofence_action} onChange={(e) => setDraft((d) => ({ ...d, geofence_action: e.target.value as RecoveryPolicy['geofence_action'] }))}>
                  <option value="rtl">Return to home (RTH)</option>
                  <option value="alert_only">Alert only</option>
                </select>
              </label>
              {field('geofence_grace_s', 'Grace period (s)', 0, 60)}
              {field('link_loss_timeout_s', 'Link-loss timeout (s)', 2, 120)}
              <label className="dm-field">
                <span>After link loss</span>
                <select className="dm-input" disabled={!isAdmin} value={P.link_loss_action} onChange={(e) => setDraft((d) => ({ ...d, link_loss_action: e.target.value as RecoveryPolicy['link_loss_action'] }))}>
                  <option value="safe_site">Divert to nearest safe site when the link returns</option>
                  <option value="vehicle_failsafe">Leave it to the vehicle failsafe</option>
                </select>
              </label>
              {field('low_battery_pct', 'Low-battery trigger (%)', 5, 80)}
              {field('battery_reserve_pct', 'Battery reserve kept for landing (%)', 0, 50)}
              <label className="dm-field">
                <span>On low battery</span>
                <select className="dm-input" disabled={!isAdmin} value={P.low_battery_action} onChange={(e) => setDraft((d) => ({ ...d, low_battery_action: e.target.value as RecoveryPolicy['low_battery_action'] }))}>
                  <option value="safe_site">Divert to nearest feasible safe site, then land</option>
                  <option value="rtl">Return to home</option>
                  <option value="vehicle_failsafe">Alert; vehicle failsafe acts</option>
                </select>
              </label>
              <div style={{ opacity: 0.75 }}>
                Monitor {policy.check_hz} Hz · position older than {policy.telemetry_max_age_s} s is never acted on · ceiling {policy.max_alt_m} m · automatic RTH:
                simulation {policy.auto_rth.simulation ? 'on' : 'off'}, <strong style={{ color: policy.auto_rth.hardware ? '#f59e0b' : undefined }}>hardware {policy.auto_rth.hardware ? 'ON' : 'off (alert only)'}</strong>
              </div>
              {isAdmin && (
                <button type="button" className="dm-btn dm-btn--primary" disabled={!Object.keys(draft).length} onClick={() => run(() => api.putPolicy(draft), 'Policy saved')}>
                  Save policy
                </button>
              )}
            </fieldset>
          )}

          {canEdit && (
            <div className="dm-card" style={{ display: 'grid', gap: 6, fontSize: '.8rem' }}>
              <strong>Add a landing site</strong>
              <input className="dm-input" placeholder="Site name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} data-testid="site-name" />
              <div style={{ display: 'flex', gap: 6 }}>
                <select className="dm-input" value={form.safety_class} onChange={(e) => setForm({ ...form, safety_class: e.target.value as LandingSite['safety_class'] })} aria-label="Safety class">
                  <option value="primary">primary</option>
                  <option value="secondary">secondary</option>
                  <option value="emergency_only">emergency only</option>
                </select>
                <select className="dm-input" value={form.availability} onChange={(e) => setForm({ ...form, availability: e.target.value as LandingSite['availability'] })} aria-label="Availability">
                  <option value="available">available</option>
                  <option value="occupied">occupied</option>
                  <option value="unavailable">unavailable</option>
                </select>
              </div>
              <input className="dm-input" placeholder="Notes (surface, obstacles, access)" value={form.notes} onChange={(e) => setForm({ ...form, notes: e.target.value })} />
              <button type="button" className={`dm-btn ${placing ? 'dm-btn--primary' : ''}`} onClick={() => setPlacing(!placing)} disabled={!form.name.trim()} data-testid="place-site">
                {placing ? 'Click the map to place it… (cancel)' : 'Place on map'}
              </button>
            </div>
          )}

          <div style={{ display: 'grid', gap: 4 }} data-testid="site-list">
            {sites.length === 0 && <p style={{ opacity: 0.7, fontSize: '.8rem' }}>No safe landing sites yet. Without one, low-battery recovery falls back to RTH.</p>}
            {sites.map((s) => (
              <div key={s.id} className="dm-card" style={{ padding: '.45rem', fontSize: '.78rem', outline: s.id === selected ? '2px solid var(--dm-slate-400)' : undefined, display: 'grid', gap: 4 }} onClick={() => setSelected(s.id)}>
                <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                  <strong>{s.name}</strong>
                  <span className="dm-mono" style={{ opacity: 0.7 }}>{s.safety_class}</span>
                  <span className="dm-mono" style={{ marginLeft: 'auto' }}>{s.latitude.toFixed(5)}, {s.longitude.toFixed(5)}</span>
                </div>
                {s.zone_issue && <div style={{ color: '#ef4444' }}>Not usable: {s.zone_issue}</div>}
                {canEdit && (
                  <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap' }}>
                    <select className="dm-input" value={s.availability} onChange={(e) => run(() => api.updateSite(s.id, { availability: e.target.value as LandingSite['availability'] }))} aria-label={`${s.name} availability`}>
                      <option value="available">available</option>
                      <option value="occupied">occupied</option>
                      <option value="unavailable">unavailable</option>
                    </select>
                    <button type="button" className="dm-btn" onClick={() => run(() => api.updateSite(s.id, { enabled: !s.enabled }))}>{s.enabled ? 'Disable' : 'Enable'}</button>
                    <button type="button" className="dm-btn" onClick={() => window.confirm(`Delete ${s.name}?`) && run(() => api.deleteSite(s.id), `Deleted ${s.name}`)}>Delete</button>
                  </div>
                )}
              </div>
            ))}
          </div>

          <div className="dm-card" style={{ fontSize: '.78rem', display: 'grid', gap: 4 }} data-testid="nearest-probe">
            <strong>Test nearest-site selection</strong>
            <span style={{ opacity: 0.75 }}>Shift-click the map to drop a test drone position (battery 25%).</span>
            {probe && probeResult && (
              <div>
                {probeResult.site ? (
                  <>Nearest feasible: <strong>{probeResult.site.name}</strong> · {probeResult.distance_m?.toFixed(0)} m{probeResult.eta_s ? ` · ~${probeResult.eta_s.toFixed(0)} s` : ''}</>
                ) : (
                  <span style={{ color: '#ef4444' }}>{probeResult.reason}</span>
                )}
                <span className="dm-mono" style={{ opacity: 0.7 }}> · computed in {probeResult.elapsed_ms.toFixed(2)} ms</span>
                {probeResult.rejected.slice(0, 5).map((r) => <div key={r.id} style={{ opacity: 0.75 }}>✗ {r.name}: {r.reason}</div>)}
              </div>
            )}
          </div>
        </section>
        <div style={{ position: 'relative', minHeight: '50vh', cursor: placing ? 'crosshair' : undefined }}>
          <MissionMap showDrones={false} fitTo={bounds} fitKey={sites.length ? 'sites' : null}>
            <GeofenceLayers geofences={zones} />
            <LandingSiteLayer sites={sites} selectedId={selected} onSelect={(s) => setSelected(s.id)} />
            <ClickToPlace active={placing} onPick={onMapPick} />
            <ShiftProbe onProbe={(lat, lon) => testNearest(lat, lon, 25)} />
          </MissionMap>
        </div>
      </div>
    </AppShell>
  )
}

function ShiftProbe({ onProbe }: { onProbe: (lat: number, lon: number) => void }) {
  useMapEvents({ click: (e) => e.originalEvent.shiftKey && onProbe(e.latlng.lat, e.latlng.lng) })
  return null
}
