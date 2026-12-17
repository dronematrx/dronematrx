import { useEffect, useState } from 'react'
import { Copy, ExternalLink, KeyRound } from 'lucide-react'
import * as api from '../../api/apiKeys'
import type { ApiKey, ApiKeyRole, NewApiKey } from '../../api/apiKeys'
import { API_BASE_URL } from '../../lib/env'
import { errText } from '../../lib/errText'
import { Msg, SettingsFrame } from './SettingsFrame'

const ROLE_HELP: Record<ApiKeyRole, string> = {
  OBSERVER: 'Reads missions, fleet, telemetry and detections',
  ANALYST: 'Like OBSERVER, and generates and downloads reports',
  OPERATOR: 'Like ANALYST, and creates, plans, starts, pauses and cancels missions',
}
const STATE_LABEL: Record<ApiKey['state'], string> = { active: 'Active', revoked: 'Revoked', expired: 'Expired', owner_inactive: 'Owner deactivated' }
const LIFETIMES = [30, 90, 180, 365]
const when = (iso: string | null, none: string) => (iso ? new Date(iso).toLocaleString() : none)

export function ApiKeysSettings() {
  const [keys, setKeys] = useState<ApiKey[]>([])
  const [pages, setPages] = useState({ page: 1, total_pages: 1, total: 0 })
  const [msg, setMsg] = useState<{ t: string; e?: boolean } | null>(null)
  const [open, setOpen] = useState(false)
  const [form, setForm] = useState({ name: '', role: 'OBSERVER' as ApiKeyRole, days: '90' })
  const [created, setCreated] = useState<NewApiKey | null>(null)
  const [copied, setCopied] = useState(false)
  const [rotating, setRotating] = useState<ApiKey | null>(null)
  const [overlap, setOverlap] = useState('24')

  const load = (page = 1) =>
    api.listApiKeys(page).then((r) => {
      setKeys(r.data)
      setPages(r.pagination)
    })
  useEffect(() => {
    load().catch((e) => setMsg({ t: errText(e), e: true }))
  }, [])

  const run = async (fn: () => Promise<unknown>, ok: string) => {
    setMsg(null)
    try {
      await fn()
      await load()
      setMsg({ t: ok })
    } catch (e) {
      setMsg({ t: errText(e), e: true })
    }
  }
  const show = (k: NewApiKey) => {
    setCopied(false)
    setCreated(k)
  }

  return (
    <SettingsFrame need="api_keys.manage">
      <section className="dm-card" style={{ display: 'grid', gap: '.6rem' }}>
        <div style={{ display: 'flex', gap: '.5rem', alignItems: 'center', flexWrap: 'wrap' }}>
          <div className="dm-card-title" style={{ margin: 0 }}>API keys ({pages.total})</div>
          <span style={{ marginLeft: 'auto', display: 'flex', gap: 4 }}>
            <a className="dm-btn" href={`${API_BASE_URL}/api/v1/docs`} target="_blank" rel="noreferrer" data-testid="api-docs-link"><ExternalLink size={14} /> API reference</a>
            <button type="button" className="dm-btn dm-btn--primary" onClick={() => setOpen(!open)} data-testid="key-create-open"><KeyRound size={14} /> New key</button>
          </span>
        </div>
        <p style={{ margin: 0, fontSize: '.8rem', opacity: 0.85 }}>
          A key lets another application use the Drone MatrX API for this organization. Treat it like a password. Keys cannot change users, settings or other keys, and cannot command real aircraft.
        </p>
        {open && (
          <form
            data-testid="key-form"
            style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(13rem, 1fr))', gap: '.6rem', alignItems: 'end' }}
            onSubmit={(e) => {
              e.preventDefault()
              void run(async () => {
                show(await api.createApiKey({ name: form.name.trim(), role: form.role, expires_in_days: form.days ? Number(form.days) : null }))
                setForm({ name: '', role: 'OBSERVER', days: '90' })
                setOpen(false)
              }, 'API key created')
            }}
          >
            <label className="dm-field"><span>Name (which application)</span><input className="dm-input" required maxLength={100} value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} data-testid="key-name" /></label>
            <label className="dm-field"><span>Role</span>
              <select className="dm-input" value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value as ApiKeyRole })} data-testid="key-role">
                {(Object.keys(ROLE_HELP) as ApiKeyRole[]).map((r) => <option key={r} value={r}>{r}</option>)}
              </select>
            </label>
            <label className="dm-field"><span>Valid for</span>
              <select className="dm-input" value={form.days} onChange={(e) => setForm({ ...form, days: e.target.value })} data-testid="key-days">
                {LIFETIMES.map((d) => <option key={d} value={d}>{d} days</option>)}
                <option value="">No expiry</option>
              </select>
            </label>
            <button type="submit" className="dm-btn dm-btn--primary" data-testid="key-submit">Create key</button>
            <p style={{ gridColumn: '1 / -1', margin: 0, fontSize: '.75rem', opacity: 0.8 }}>{ROLE_HELP[form.role]}</p>
          </form>
        )}
        {created && (
          <div className="dm-card" role="status" style={{ display: 'grid', gap: '.4rem', fontSize: '.8rem' }} data-testid="key-created">
            <strong>{created.name}: copy the key now. It is not stored and cannot be shown again.</strong>
            <div style={{ display: 'flex', gap: '.5rem', alignItems: 'center', flexWrap: 'wrap' }}>
              <code style={{ overflowWrap: 'anywhere' }} data-testid="key-secret">{created.api_key}</code>
              <button type="button" className="dm-btn" onClick={() => void navigator.clipboard?.writeText(created.api_key).then(() => setCopied(true))}><Copy size={13} /> {copied ? 'Copied' : 'Copy'}</button>
              <button type="button" className="dm-btn" onClick={() => setCreated(null)} data-testid="key-hide">I have saved it</button>
            </div>
          </div>
        )}
        {rotating && (
          <form
            className="dm-card"
            style={{ display: 'flex', gap: '.6rem', alignItems: 'end', flexWrap: 'wrap' }}
            data-testid="key-rotate-form"
            onSubmit={(e) => {
              e.preventDefault()
              const k = rotating
              void run(async () => {
                show(await api.rotateApiKey(k.id, Number(overlap)))
                setRotating(null)
              }, 'API key rotated')
            }}
          >
            <label className="dm-field"><span>Replace “{rotating.name}”; the old key</span>
              <select className="dm-input" value={overlap} onChange={(e) => setOverlap(e.target.value)} data-testid="key-overlap">
                <option value="0">stops working now</option>
                <option value="1">works for 1 more hour</option>
                <option value="24">works for 24 more hours</option>
                <option value="168">works for 7 more days</option>
              </select>
            </label>
            <button type="submit" className="dm-btn dm-btn--primary" data-testid="key-rotate-submit">Rotate</button>
            <button type="button" className="dm-btn" onClick={() => setRotating(null)}>Cancel</button>
          </form>
        )}
        <Msg text={msg?.t ?? null} error={msg?.e} />
        <div style={{ overflowX: 'auto' }}>
          <table className="dm-data-table" data-testid="keys-table">
            <thead><tr><th>Name</th><th>Key</th><th>Role</th><th>Status</th><th>Created</th><th>Expires</th><th>Last used</th><th>Requests</th><th /></tr></thead>
            <tbody>
              {keys.length === 0 && <tr><td colSpan={9}>No API keys yet</td></tr>}
              {keys.map((k) => (
                <tr key={k.id} data-testid="key-row" data-name={k.name} data-state={k.state} style={{ opacity: k.state === 'active' ? 1 : 0.55 }}>
                  <td title={k.owner_email ? `Created by ${k.owner_email}` : undefined}>{k.name}</td>
                  <td className="dm-mono">{k.prefix}…</td>
                  <td>{k.role}</td>
                  <td>{STATE_LABEL[k.state]}</td>
                  <td className="dm-mono">{when(k.created_at, '')}</td>
                  <td className="dm-mono">{when(k.expires_at, 'never')}</td>
                  <td className="dm-mono">{when(k.last_used_at, 'never')}</td>
                  <td className="dm-mono">{k.request_count}</td>
                  <td style={{ whiteSpace: 'nowrap' }}>
                    {k.state === 'active' && (
                      <>
                        <button type="button" className="dm-btn" onClick={() => setRotating(k)} data-testid="key-rotate">Rotate</button>
                        <button type="button" className="dm-btn" data-testid="key-revoke" onClick={() => {
                          if (window.confirm(`Revoke "${k.name}"? Applications that use it stop working immediately. This cannot be undone.`)) void run(() => api.revokeApiKey(k.id), 'API key revoked')
                        }}>Revoke</button>
                      </>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {pages.total_pages > 1 && (
          <div style={{ display: 'flex', gap: '.5rem', alignItems: 'center', fontSize: '.8rem' }}>
            <button type="button" className="dm-btn" disabled={pages.page <= 1} onClick={() => void load(pages.page - 1)}>Previous</button>
            Page {pages.page} of {pages.total_pages}
            <button type="button" className="dm-btn" disabled={pages.page >= pages.total_pages} onClick={() => void load(pages.page + 1)}>Next</button>
          </div>
        )}
      </section>
    </SettingsFrame>
  )
}
