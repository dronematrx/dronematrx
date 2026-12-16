import { useEffect, useState } from 'react'
import { Save, Upload } from 'lucide-react'
import * as adminApi from '../../api/admin'
import type { Organization, OrganizationPatch } from '../../api/admin'
import { useCan } from '../../lib/permissions'
import { Msg, SettingsFrame } from './SettingsFrame'
import { errText } from '../../lib/errText'

const TEXT_FIELDS: [keyof OrganizationPatch, string, string][] = [
  ['name', 'Name', 'text'],
  ['contact_email', 'Contact e-mail', 'email'],
  ['contact_phone', 'Contact phone', 'tel'],
  ['website', 'Website', 'url'],
  ['timezone', 'Time zone (IANA, e.g. Asia/Kolkata)', 'text'],
]
const DEFAULT_LABELS: Record<string, string> = {
  default_altitude_m: 'Default altitude (m)', default_speed_mps: 'Default speed (m/s)', default_overlap_pct: 'Default image overlap (%)',
  low_battery_warning_pct: 'Low-battery warning (%)', require_preflight_checklist: 'Require pre-flight checklist',
}

export function OrganizationSettings() {
  const canEdit = useCan('organization.manage')
  const [org, setOrg] = useState<Organization | null>(null)
  const [form, setForm] = useState<OrganizationPatch>({})
  const [logo, setLogo] = useState<string | null>(null)
  const [msg, setMsg] = useState<{ t: string; e?: boolean } | null>(null)

  const load = () =>
    adminApi.getOrganization().then(async (o) => {
    setOrg(o)
    setForm({ name: o.name, description: o.description, contact_email: o.contact_email, contact_phone: o.contact_phone, address: o.address, website: o.website, timezone: o.timezone, preferences: { ...o.preferences }, operational_defaults: { ...o.operational_defaults } })
    if (o.has_logo) setLogo(await adminApi.fetchLogoUrl())
    })
  useEffect(() => {
    load().catch((e) => setMsg({ t: errText(e), e: true }))
  }, [])

  const save = async () => {
    setMsg(null)
    try {
      // send only what changed
      const changes: OrganizationPatch = {}
      for (const [k, v] of Object.entries(form) as [keyof OrganizationPatch, unknown][]) {
        const before = org?.[k as keyof Organization]
        if (JSON.stringify(before ?? null) !== JSON.stringify(v ?? null)) (changes as Record<string, unknown>)[k] = v === '' ? null : v
      }
      if (!Object.keys(changes).length) return setMsg({ t: 'Nothing changed' })
      await adminApi.patchOrganization(changes)
      await load()
      setMsg({ t: 'Organization settings saved' })
    } catch (e) {
      setMsg({ t: errText(e), e: true })
    }
  }

  if (!org) return <SettingsFrame need="organization.view"><Msg text={msg?.t ?? 'Loading…'} error={msg?.e} /></SettingsFrame>
  const dis = !canEdit
  return (
    <SettingsFrame need="organization.view">
      <section className="dm-card" data-testid="org-settings" style={{ display: 'grid', gap: '.75rem' }}>
        <div className="dm-card-title">Organization profile</div>
        {!canEdit && <p style={{ margin: 0, fontSize: '.8rem', opacity: 0.8 }}>Read only: only administrators can change organization settings.</p>}
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(16rem, 1fr))', gap: '.75rem' }}>
          {TEXT_FIELDS.map(([k, label, type]) => (
            <label key={k} className="dm-field">
              <span>{label}</span>
              <input className="dm-input" type={type} disabled={dis} value={(form[k] as string | null) ?? ''} onChange={(e) => setForm({ ...form, [k]: e.target.value })} data-testid={`org-${k}`} />
            </label>
          ))}
        </div>
        <label className="dm-field"><span>Description</span><textarea className="dm-input" rows={2} disabled={dis} value={form.description ?? ''} onChange={(e) => setForm({ ...form, description: e.target.value })} /></label>
        <label className="dm-field"><span>Address</span><textarea className="dm-input" rows={2} disabled={dis} value={form.address ?? ''} onChange={(e) => setForm({ ...form, address: e.target.value })} /></label>
      </section>

      <section className="dm-card" style={{ display: 'grid', gap: '.75rem' }}>
        <div className="dm-card-title">Logo</div>
        <div style={{ display: 'flex', gap: '1rem', alignItems: 'center' }}>
          {logo ? <img src={logo} alt="Organization logo" style={{ maxHeight: 64, maxWidth: 200, background: '#fff', padding: 4, borderRadius: 4 }} /> : <span style={{ opacity: 0.7 }}>No logo</span>}
          {canEdit && (
            <label className="dm-btn" style={{ cursor: 'pointer' }}>
              <Upload size={14} /> Upload PNG / JPEG / WebP (≤ 512 KB)
              <input
                type="file"
                accept="image/png,image/jpeg,image/webp"
                hidden
                data-testid="org-logo-input"
                onChange={async (e) => {
                  const f = e.target.files?.[0]
                  e.target.value = ''
                  if (!f) return
                  try {
                    await adminApi.uploadLogo(f)
                    setLogo(await adminApi.fetchLogoUrl())
                    setMsg({ t: 'Logo updated' })
                  } catch (err) {
                    setMsg({ t: errText(err), e: true })
                  }
                }}
              />
            </label>
          )}
        </div>
      </section>

      <section className="dm-card" style={{ display: 'grid', gap: '.75rem' }}>
        <div className="dm-card-title">Preferences</div>
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(14rem, 1fr))', gap: '.75rem' }}>
          {Object.entries(org.preference_options).map(([k, opt]) => (
            <label key={k} className="dm-field">
              <span>{k.replace(/_/g, ' ')}</span>
              {Array.isArray(opt) && typeof opt[0] === 'string' ? (
                <select className="dm-input" disabled={dis} value={String(form.preferences?.[k] ?? '')} onChange={(e) => setForm({ ...form, preferences: { ...form.preferences, [k]: e.target.value } })}>
                  <option value="">(default)</option>
                  {(opt as string[]).map((o) => <option key={o} value={o}>{o}</option>)}
                </select>
              ) : (
                <input className="dm-input" type="number" min={(opt as number[])[0]} max={(opt as number[])[1]} disabled={dis} value={String(form.preferences?.[k] ?? '')} onChange={(e) => setForm({ ...form, preferences: { ...form.preferences, [k]: e.target.value === '' ? '' : Number(e.target.value) } })} />
              )}
            </label>
          ))}
        </div>
        <div className="dm-card-title">Operational defaults</div>
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(14rem, 1fr))', gap: '.75rem' }}>
          {Object.entries(org.default_ranges).map(([k, range]) =>
            range === null ? (
              <label key={k} style={{ display: 'flex', gap: '.4rem', alignItems: 'center' }}>
                <input type="checkbox" disabled={dis} checked={Boolean(form.operational_defaults?.[k])} onChange={(e) => setForm({ ...form, operational_defaults: { ...form.operational_defaults, [k]: e.target.checked } })} />
                {DEFAULT_LABELS[k] ?? k}
              </label>
            ) : (
              <label key={k} className="dm-field">
                <span>{DEFAULT_LABELS[k] ?? k} ({range[0]}–{range[1]})</span>
                <input className="dm-input" type="number" min={range[0]} max={range[1]} disabled={dis} value={String(form.operational_defaults?.[k] ?? '')} data-testid={`org-default-${k}`} onChange={(e) => setForm({ ...form, operational_defaults: { ...form.operational_defaults, [k]: e.target.value === '' ? (undefined as unknown as number) : Number(e.target.value) } })} />
              </label>
            ),
          )}
        </div>
      </section>
      {canEdit && (
        <div style={{ display: 'flex', gap: '.75rem', alignItems: 'center' }}>
          <button type="button" className="dm-btn dm-btn--primary" onClick={save} data-testid="org-save"><Save size={14} /> Save changes</button>
          <Msg text={msg?.t ?? null} error={msg?.e} />
        </div>
      )}
      {!canEdit && <Msg text={msg?.t ?? null} error={msg?.e} />}
    </SettingsFrame>
  )
}
