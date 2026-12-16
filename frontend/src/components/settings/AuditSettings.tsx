import { Fragment, useEffect, useState } from 'react'
import { Download, Search } from 'lucide-react'
import * as adminApi from '../../api/admin'
import type { AuditFilter, AuditRow } from '../../api/admin'
import { useCan } from '../../lib/permissions'
import { Msg, SettingsFrame } from './SettingsFrame'
import { errText } from '../../lib/errText'

const PAGE = 50

export function AuditSettings() {
  const canExport = useCan('audit.export')
  const [filter, setFilter] = useState<AuditFilter>({})
  const [draft, setDraft] = useState<AuditFilter & { from?: string; to?: string }>({})
  const [page, setPage] = useState(1)
  const [rows, setRows] = useState<AuditRow[]>([])
  const [total, setTotal] = useState(0)
  const [facets, setFacets] = useState<{ actions: string[]; resources: string[]; outcomes: string[] }>({ actions: [], resources: [], outcomes: [] })
  const [open, setOpen] = useState<string | null>(null)
  const [msg, setMsg] = useState<{ t: string; e?: boolean } | null>(null)

  useEffect(() => {
    adminApi.listAudit(filter, page, PAGE).then((r) => {
      setRows(r.items)
      setTotal(r.total)
      setFacets(r.facets)
    }).catch((e) => setMsg({ t: errText(e), e: true }))
  }, [filter, page])

  const apply = () => {
    const f: AuditFilter = { action: draft.action, resource: draft.resource, outcome: draft.outcome, q: draft.q?.trim() || undefined }
    if (draft.from) f.start = new Date(`${draft.from}T00:00:00`).toISOString()
    if (draft.to) f.end = new Date(`${draft.to}T23:59:59.999`).toISOString()
    setPage(1)
    setFilter(f)
  }
  const pages = Math.max(1, Math.ceil(total / PAGE))

  return (
    <SettingsFrame need="audit.view">
      <p style={{ margin: 0, fontSize: '.8rem', opacity: 0.85 }}>Append-only record of security-relevant actions in this organization (the database refuses edits and deletes).</p>
      <form onSubmit={(e) => { e.preventDefault(); apply() }} style={{ display: 'flex', gap: '.5rem', flexWrap: 'wrap', alignItems: 'end' }} data-testid="audit-filters">
        <label className="dm-field"><span>Search</span><input className="dm-input" maxLength={100} value={draft.q ?? ''} onChange={(e) => setDraft({ ...draft, q: e.target.value })} placeholder="e-mail, action, id…" data-testid="audit-q" /></label>
        <label className="dm-field"><span>Action</span><select className="dm-input" value={draft.action ?? ''} onChange={(e) => setDraft({ ...draft, action: e.target.value || undefined })} data-testid="audit-action"><option value="">Any</option>{facets.actions.map((a) => <option key={a}>{a}</option>)}</select></label>
        <label className="dm-field"><span>Resource</span><select className="dm-input" value={draft.resource ?? ''} onChange={(e) => setDraft({ ...draft, resource: e.target.value || undefined })}><option value="">Any</option>{facets.resources.map((a) => <option key={a}>{a}</option>)}</select></label>
        <label className="dm-field"><span>Outcome</span><select className="dm-input" value={draft.outcome ?? ''} onChange={(e) => setDraft({ ...draft, outcome: e.target.value || undefined })} data-testid="audit-outcome"><option value="">Any</option>{facets.outcomes.map((a) => <option key={a}>{a}</option>)}</select></label>
        <label className="dm-field"><span>From</span><input className="dm-input" type="date" value={draft.from ?? ''} onChange={(e) => setDraft({ ...draft, from: e.target.value })} /></label>
        <label className="dm-field"><span>To</span><input className="dm-input" type="date" value={draft.to ?? ''} onChange={(e) => setDraft({ ...draft, to: e.target.value })} /></label>
        <button type="submit" className="dm-btn dm-btn--primary" data-testid="audit-apply"><Search size={14} /> Filter</button>
        {canExport && (
          <button type="button" className="dm-btn" data-testid="audit-export" onClick={() => adminApi.exportAudit(filter).then(() => setMsg({ t: 'CSV downloaded (export is itself audited)' })).catch((e) => setMsg({ t: errText(e), e: true }))}>
            <Download size={14} /> Export CSV
          </button>
        )}
      </form>
      <Msg text={msg?.t ?? null} error={msg?.e} />
      <div style={{ fontSize: '.75rem', opacity: 0.8 }} data-testid="audit-total">{total} event(s) · page {page} / {pages}</div>
      <table className="dm-data-table" data-testid="audit-table">
        <thead><tr><th>Time</th><th>User</th><th>Action</th><th>Resource</th><th>Outcome</th><th>IP</th></tr></thead>
        <tbody>
          {rows.map((r) => (
            <Fragment key={r.id}>
              <tr data-testid="audit-row" onClick={() => setOpen(open === r.id ? null : r.id)} style={{ cursor: 'pointer' }}>
                <td className="dm-mono">{r.timestamp ? new Date(r.timestamp).toLocaleString() : ''}</td>
                <td className="dm-mono">{r.user_email ?? '—'}</td>
                <td>{r.action}</td>
                <td>{r.resource}{r.resource_id ? <span className="dm-mono" style={{ opacity: 0.6 }}> {r.resource_id.slice(0, 8)}</span> : null}</td>
                <td style={{ color: r.outcome === 'success' ? undefined : '#eb6263', fontWeight: r.outcome === 'success' ? 400 : 700 }}>{r.outcome}</td>
                <td className="dm-mono">{r.ip_address ?? ''}</td>
              </tr>
              {open === r.id && (
                <tr><td colSpan={6}><pre className="dm-mono" style={{ margin: 0, fontSize: '.72rem', whiteSpace: 'pre-wrap' }}>{JSON.stringify(r.metadata, null, 2)}</pre></td></tr>
              )}
            </Fragment>
          ))}
        </tbody>
      </table>
      <div style={{ display: 'flex', gap: 4 }}>
        <button type="button" className="dm-btn" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</button>
        <button type="button" className="dm-btn" disabled={page >= pages} onClick={() => setPage(page + 1)}>Next</button>
      </div>
    </SettingsFrame>
  )
}
