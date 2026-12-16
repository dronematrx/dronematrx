import { useEffect, useState } from 'react'
import { PlugZap, Save } from 'lucide-react'
import * as sysApi from '../../api/system'
import type { Plugin } from '../../api/system'
import { useCan } from '../../lib/permissions'
import { Msg, SettingsFrame } from './SettingsFrame'
import { errText } from '../../lib/errText'

function StatusTag({ status }: { status: string }) {
  const ok = status === 'ok'
  const bad = status === 'down' || status === 'failed' || status === 'error'
  return (
    <span data-testid="plugin-status" style={{ fontSize: '.7rem', padding: '.1rem .45rem', borderRadius: 999, border: '1px solid currentColor', color: ok ? '#53c556' : bad ? '#eb6263' : '#9C9FAB' }}>
      {ok ? '✓ ' : bad ? '✕ ' : '• '}{status}
    </span>
  )
}

function PluginCard({ p, onChanged }: { p: Plugin; onChanged: () => void }) {
  const canManage = useCan('plugins.manage')
  const [cfg, setCfg] = useState<Record<string, unknown>>(p.config)
  const [msg, setMsg] = useState<{ t: string; e?: boolean } | null>(null)
  const [busy, setBusy] = useState(false)
  const act = async (fn: () => Promise<unknown>, ok: string) => {
    setBusy(true)
    setMsg(null)
    try {
      await fn()
      setMsg({ t: ok })
      onChanged()
    } catch (e) {
      setMsg({ t: errText(e), e: true })
    } finally {
      setBusy(false)
    }
  }
  const fields = Object.entries(p.config_fields)
  return (
    <section className="dm-card" data-testid={`plugin-${p.key}`} style={{ display: 'grid', gap: '.5rem', opacity: p.enabled ? 1 : 0.75 }}>
      <div style={{ display: 'flex', gap: '.5rem', alignItems: 'center', flexWrap: 'wrap' }}>
        <strong>{p.name}</strong>
        {p.version && <span className="dm-mono" style={{ fontSize: '.7rem', opacity: 0.7 }}>v{p.version}</span>}
        <StatusTag status={p.enabled ? p.status : 'disabled'} />
        {!p.toggleable && <span style={{ fontSize: '.7rem', opacity: 0.7 }}>core</span>}
        <span style={{ marginLeft: 'auto', display: 'flex', gap: 4 }}>
          <button type="button" className="dm-btn" disabled={busy} onClick={() => act(async () => { const r = await sysApi.testPlugin(p.key); if (!r.ok) throw new Error(`Test failed: ${r.message}`) }, 'Connection test passed')} data-testid={`plugin-test-${p.key}`}>
            <PlugZap size={13} /> Test
          </button>
          {canManage && p.toggleable && (
            <button type="button" className="dm-btn" disabled={busy} data-testid={`plugin-toggle-${p.key}`} onClick={() => {
              if (p.enabled && !window.confirm(`Disable ${p.name}? Features that depend on it stop working for the whole organization.`)) return
              void act(() => sysApi.patchPlugin(p.key, { enabled: !p.enabled, confirm: true }), p.enabled ? 'Disabled' : 'Enabled')
            }}>{p.enabled ? 'Disable' : 'Enable'}</button>
          )}
        </span>
      </div>
      <p style={{ margin: 0, fontSize: '.8rem', opacity: 0.85 }}>{p.description}</p>
      <div style={{ fontSize: '.72rem', opacity: 0.75 }}>
        Last check {p.last_checked_at ? new Date(p.last_checked_at).toLocaleString() : 'never'} · last success {p.last_success_at ? new Date(p.last_success_at).toLocaleString() : 'never'}
        {p.last_error && <span style={{ color: '#eb6263' }}> · {p.last_error}</span>}
      </div>
      {p.secrets.length > 0 && (
        <div style={{ fontSize: '.72rem' }}>
          Secrets (server environment, never shown): {p.secrets.map((s) => <span key={s.name} className="dm-mono" style={{ marginRight: 8 }}>{s.name} {s.configured ? '✓ set' : '✕ not set'}</span>)}
        </div>
      )}
      {fields.length > 0 && (
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(14rem, 1fr))', gap: '.5rem', alignItems: 'end' }}>
          {fields.map(([k, f]) => (
            <label key={k} className="dm-field">
              <span>{f.label ?? k.replace(/_/g, ' ')}{f.min != null ? ` (${f.min}–${f.max})` : ''}</span>
              {f.type === 'bool' || f.type === 'boolean' ? (
                <input type="checkbox" disabled={!canManage} checked={Boolean(cfg[k])} onChange={(e) => setCfg({ ...cfg, [k]: e.target.checked })} />
              ) : (
                <input className="dm-input" disabled={!canManage} type={f.type === 'number' || f.type === 'int' ? 'number' : 'text'} value={String(cfg[k] ?? '')} onChange={(e) => setCfg({ ...cfg, [k]: f.type === 'number' || f.type === 'int' ? Number(e.target.value) : e.target.value })} data-testid={`plugin-${p.key}-${k}`} />
              )}
            </label>
          ))}
          {canManage && (
            <button type="button" className="dm-btn dm-btn--primary" disabled={busy} data-testid={`plugin-save-${p.key}`} onClick={() => act(async () => {
              await sysApi.validatePlugin(p.key, cfg)
              await sysApi.patchPlugin(p.key, { config: cfg })
            }, 'Configuration saved')}><Save size={13} /> Save</button>
          )}
        </div>
      )}
      <Msg text={msg?.t ?? null} error={msg?.e} />
    </section>
  )
}

export function PluginsSettings() {
  const [plugins, setPlugins] = useState<Plugin[]>([])
  const [error, setError] = useState<string | null>(null)
  const load = () => sysApi.listPlugins().then((p) => { setPlugins(p); setError(null) }).catch((e) => setError(errText(e)))
  useEffect(() => {
    void load()
  }, [])
  return (
    <SettingsFrame need="plugins.view">
      <p style={{ margin: 0, fontSize: '.85rem', opacity: 0.85 }}>Integrations that exist in this deployment. Settings are per organization; passwords and tokens stay in the server environment.</p>
      <Msg text={error} error />
      {plugins.map((p) => <PluginCard key={`${p.key}-${p.enabled}-${p.last_checked_at}`} p={p} onChanged={load} />)}
    </SettingsFrame>
  )
}
