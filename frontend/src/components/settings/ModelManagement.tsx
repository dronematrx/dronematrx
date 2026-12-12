import { useCallback, useEffect, useState, type FormEvent } from 'react'
import { listDrones } from '../../api/drones'
import * as api from '../../api/models'
import type { MlModel, ModelStatus, RuntimeInfo } from '../../api/models'
import type { Drone } from '../../api/types'
import { useAuthStore } from '../../store/useAuthStore'
import { AppShell } from '../layout/AppShell'
import { SettingsTabs } from './SettingsTabs'

const STATUS_STYLE: Record<ModelStatus, { bg: string; label: string }> = {
  uploaded: { bg: '#334155', label: 'Uploaded · needs simulation validation' },
  validating: { bg: '#1e40af', label: 'Validating…' },
  validation_failed: { bg: '#7f1d1d', label: 'Validation failed' },
  simulation_validated: { bg: '#065f46', label: 'Simulation validated · awaiting approval' },
  ready_for_deployment: { bg: '#047857', label: 'Approved · ready to deploy' },
  deployed: { bg: '#15803d', label: 'Deployed' },
  disabled: { bg: '#3f3f46', label: 'Disabled' },
}

const msg = (e: unknown) => (e instanceof Error ? e.message : 'Request failed')

export function ModelManagement() {
  const role = useAuthStore((s) => s.user?.role)
  const isAdmin = role === 'ADMIN'
  const canTune = isAdmin || role === 'OPERATOR'
  const [models, setModels] = useState<MlModel[]>([])
  const [runtime, setRuntime] = useState<RuntimeInfo | null>(null)
  const [drones, setDrones] = useState<Drone[]>([])
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)

  const refresh = useCallback(() => {
    api.listModels().then(setModels).catch((e) => setErr(msg(e)))
  }, [])
  useEffect(() => {
    refresh()
    api.runtimeInfo().then(setRuntime).catch(() => undefined)
    listDrones().then((r) => setDrones(r.items)).catch(() => undefined)
  }, [refresh])

  const act = async (id: string, fn: () => Promise<unknown>) => {
    setBusy(id)
    setErr(null)
    try {
      await fn()
      refresh()
    } catch (e) {
      setErr(msg(e))
      refresh()
    } finally {
      setBusy(null)
    }
  }

  return (
    <AppShell title="Settings" actions={<SettingsTabs />}>
      <div style={{ display: 'grid', gap: 'var(--dm-space-md)', maxWidth: 1200 }}>
        <h2 style={{ margin: 0, fontSize: '1.2rem', textTransform: 'uppercase', letterSpacing: '.06em' }}>Model Management</h2>
        {runtime && (
          <div className="dm-card" style={{ fontSize: '.8rem', display: 'grid', gap: 4 }} data-testid="runtime-info">
            <div>
              ONNX Runtime {runtime.onnxruntime} on this server · providers in use: <strong>{runtime.selected.join(' → ')}</strong>
              {runtime.skipped.length > 0 && <span style={{ opacity: 0.7 }}> (not available here: {runtime.skipped.join(', ')})</span>}
            </div>
            <div style={{ color: '#f59e0b' }}>
              Crop-stress classification: {runtime.crop_stress.status} — {runtime.crop_stress.reason}
            </div>
          </div>
        )}
        {err && <div role="alert" className="dm-error">{err}</div>}
        {isAdmin && <UploadForm limitMb={runtime?.upload_limit_mb ?? 200} onDone={refresh} onError={setErr} />}
        {models.length === 0 && <p style={{ opacity: 0.7 }}>No models registered.</p>}
        {models.map((m) => (
          <ModelCard key={m.id} m={m} drones={drones} isAdmin={isAdmin} canTune={canTune} busy={busy === m.id} act={(fn) => act(m.id, fn)} />
        ))}
      </div>
    </AppShell>
  )
}

function UploadForm({ limitMb, onDone, onError }: { limitMb: number; onDone: () => void; onError: (s: string | null) => void }) {
  const [file, setFile] = useState<File | null>(null)
  const [name, setName] = useState('')
  const [task, setTask] = useState('')
  const [labels, setLabels] = useState('')
  const [threshold, setThreshold] = useState(0.35)
  const [sending, setSending] = useState(false)
  const submit = async (e: FormEvent) => {
    e.preventDefault()
    if (!file) return
    if (file.size > limitMb * 1024 * 1024) return onError(`File is larger than the ${limitMb} MB limit`)
    setSending(true)
    onError(null)
    try {
      const m = await api.uploadModel(file, name || file.name.replace(/\.onnx$/i, ''), task, labels, threshold)
      if (m.status === 'validation_failed') onError(`Uploaded but rejected: ${m.validation.structural?.detail ?? 'validation failed'}`)
      setFile(null)
      setName('')
      onDone()
    } catch (err) {
      onError(msg(err))
    } finally {
      setSending(false)
    }
  }
  return (
    <form className="dm-card" onSubmit={submit} style={{ display: 'grid', gap: 6, fontSize: '.85rem' }} data-testid="model-upload">
      <strong>Upload an ONNX model</strong>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'end' }}>
        <label className="dm-field">
          <span>File (.onnx, ≤ {limitMb} MB)</span>
          <input type="file" accept=".onnx" onChange={(e) => setFile(e.target.files?.[0] ?? null)} data-testid="model-file" />
        </label>
        <label className="dm-field">
          <span>Name</span>
          <input className="dm-input" value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. person-detector" />
        </label>
        <label className="dm-field">
          <span>Task</span>
          <select className="dm-input" value={task} onChange={(e) => setTask(e.target.value)}>
            <option value="">auto-detect</option>
            <option value="detection">detection (YOLOv8)</option>
            <option value="classification">classification</option>
          </select>
        </label>
        <label className="dm-field">
          <span>Class labels (optional, comma-separated)</span>
          <input className="dm-input" value={labels} onChange={(e) => setLabels(e.target.value)} placeholder="read from model metadata" />
        </label>
        <label className="dm-field">
          <span>Confidence ≥</span>
          <input className="dm-input" type="number" min={0.01} max={0.99} step={0.01} value={threshold} onChange={(e) => setThreshold(Number(e.target.value))} style={{ width: 80 }} />
        </label>
        <button className="dm-btn dm-btn--primary" disabled={!file || sending} type="submit">
          {sending ? 'Uploading & checking…' : 'Upload'}
        </button>
      </div>
      <small style={{ opacity: 0.7 }}>
        The file is checked immediately (ONNX structure, no external weights or custom operators, input/output shapes, a test run). It must then pass validation on simulation
        camera frames and be approved by an admin before it can be deployed — to simulated drones first.
      </small>
    </form>
  )
}

function ModelCard({ m, drones, isAdmin, canTune, busy, act }: { m: MlModel; drones: Drone[]; isAdmin: boolean; canTune: boolean; busy: boolean; act: (fn: () => Promise<unknown>) => void }) {
  const [thr, setThr] = useState(m.confidence_threshold)
  const [targets, setTargets] = useState<string[]>([])
  const [allowHw, setAllowHw] = useState(false)
  const st = STATUS_STYLE[m.status]
  const sim = m.validation.simulation
  const structural = m.validation.structural
  const deployedTo = new Set(m.deployment.targets ?? [])
  const pickedHw = targets.some((id) => drones.find((d) => d.id === id && (d.hardware || !d.simulated)))
  return (
    <div className="dm-card" style={{ display: 'grid', gap: 6, fontSize: '.82rem' }} data-testid="model-card">
      <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
        <strong style={{ fontSize: '1rem' }}>
          {m.name} v{m.version}
        </strong>
        {m.bundled && <span className="dm-mono" style={{ fontSize: '.7rem', opacity: 0.8 }}>BUNDLED · {m.validation.license}</span>}
        <span data-testid="model-status" style={{ background: st.bg, padding: '1px 8px', borderRadius: 4 }}>{st.label}</span>
        <span className="dm-mono" style={{ opacity: 0.6, marginLeft: 'auto' }} title={m.sha256}>
          {m.task} · {(m.size_bytes / 1e6).toFixed(1)} MB · sha256 {m.sha256.slice(0, 12)}…
        </span>
      </div>
      <div className="dm-mono" style={{ opacity: 0.75 }}>
        in {JSON.stringify(m.contract.input_shape ?? [])} → out {JSON.stringify(m.contract.output_shape ?? [])} · opset {m.contract.opset ?? '?'} · {m.labels.length} classes
        {m.labels.length > 0 && m.labels.length <= 12 && `: ${m.labels.join(', ')}`}
      </div>
      {structural && !structural.passed && <div style={{ color: '#ef4444' }}>Rejected ({structural.reason}): {structural.detail}</div>}
      {sim && (
        <div style={{ borderLeft: `3px solid ${sim.passed ? '#22c55e' : '#ef4444'}`, paddingLeft: 8 }}>
          Simulation validation {sim.passed ? 'passed' : 'failed'} · {new Date(sim.at).toLocaleString()} · {sim.frame_source}
          {sim.benchmark && (
            <div className="dm-mono" style={{ opacity: 0.8 }}>
              {sim.benchmark.fps} FPS · p95 {sim.benchmark.total_ms.p95} ms · load {sim.benchmark.load_ms} ms · {sim.benchmark.providers.join(', ')}
            </div>
          )}
          {sim.detections_by_label && <div>Detections: {Object.entries(sim.detections_by_label).map(([k, v]) => `${k} ${v}`).join(', ') || 'none'}</div>}
          {sim.detail && <div style={{ color: '#ef4444' }}>{sim.detail}</div>}
          {sim.host_note && <div style={{ opacity: 0.6 }}>{sim.host_note}</div>}
        </div>
      )}
      {deployedTo.size > 0 && (
        <div>
          Deployed to: {[...deployedTo].map((id) => drones.find((d) => d.id === id)?.name ?? id.slice(0, 8)).join(', ')}
          {m.deployment.hardware_note && <span style={{ color: '#f59e0b' }}> · {m.deployment.hardware_note}</span>}
        </div>
      )}

      <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center' }}>
        {canTune && m.status !== 'validation_failed' && (
          <label style={{ display: 'flex', gap: 4, alignItems: 'center' }}>
            Confidence ≥
            <input className="dm-input" type="number" min={0.01} max={0.99} step={0.01} value={thr} onChange={(e) => setThr(Number(e.target.value))} style={{ width: 72 }} aria-label="Confidence threshold" />
            <button type="button" className="dm-btn" disabled={busy || thr === m.confidence_threshold} onClick={() => act(() => api.setThreshold(m.id, thr))}>
              Save
            </button>
          </label>
        )}
        {isAdmin && ['uploaded', 'simulation_validated', 'ready_for_deployment'].includes(m.status) && (
          <button type="button" className="dm-btn" disabled={busy} onClick={() => act(() => api.validateModel(m.id))} data-testid="validate-model">
            {busy ? 'Running…' : 'Validate in simulation'}
          </button>
        )}
        {isAdmin && m.status === 'simulation_validated' && (
          <button type="button" className="dm-btn dm-btn--primary" disabled={busy} onClick={() => act(() => api.approveModel(m.id))}>
            Approve for deployment
          </button>
        )}
        {isAdmin && m.status !== 'disabled' && (
          <button type="button" className="dm-btn" disabled={busy} onClick={() => act(() => api.disableModel(m.id))}>
            Disable
          </button>
        )}
        {isAdmin && m.status === 'disabled' && (
          <button type="button" className="dm-btn" disabled={busy} onClick={() => act(() => api.enableModel(m.id))}>
            Re-enable (re-validate)
          </button>
        )}
        {isAdmin && !m.bundled && m.status !== 'deployed' && (
          <button type="button" className="dm-btn" disabled={busy} onClick={() => window.confirm(`Delete ${m.name} v${m.version}?`) && act(() => api.deleteModel(m.id))}>
            Delete
          </button>
        )}
      </div>

      {isAdmin && (m.status === 'ready_for_deployment' || m.status === 'deployed') && (
        <fieldset style={{ border: '1px solid var(--dm-border, #334155)', borderRadius: 6, padding: '.4rem .6rem' }}>
          <legend>Deploy to drones (simulation first)</legend>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 10 }}>
            {drones.map((d) => {
              const hw = d.hardware || !d.simulated
              return (
                <label key={d.id} style={{ display: 'flex', gap: 4, alignItems: 'center', color: hw ? '#f59e0b' : undefined }}>
                  <input type="checkbox" checked={targets.includes(d.id)} onChange={(e) => setTargets((xs) => (e.target.checked ? [...xs, d.id] : xs.filter((x) => x !== d.id)))} />
                  {d.name} {hw ? '(HARDWARE)' : '(sim)'} {deployedTo.has(d.id) ? '✓' : ''}
                </label>
              )
            })}
          </div>
          {pickedHw && (
            <label style={{ display: 'flex', gap: 4, color: '#f59e0b', marginTop: 4 }}>
              <input type="checkbox" checked={allowHw} onChange={(e) => setAllowHw(e.target.checked)} />I confirm deployment to real aircraft (companion install on hardware is not yet tested)
            </label>
          )}
          <button type="button" className="dm-btn dm-btn--primary" style={{ marginTop: 6 }} disabled={busy || !targets.length || (pickedHw && !allowHw)}
            onClick={() => act(async () => { await api.deployModel(m.id, targets, allowHw); setTargets([]) })}>
            Deploy
          </button>
        </fieldset>
      )}
    </div>
  )
}
