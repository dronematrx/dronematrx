import { useEffect, useState } from 'react'
import { Copy, UserPlus } from 'lucide-react'
import * as adminApi from '../../api/admin'
import type { AdminUser, Invitation } from '../../api/admin'
import type { UserRole } from '../../api/types'
import { useCan } from '../../lib/permissions'
import { Msg, SettingsFrame } from './SettingsFrame'
import { errText } from '../../lib/errText'

const ROLE_HELP: Record<UserRole, string> = {
  ADMIN: 'Everything, including users, organization, plugins and the audit log',
  OPERATOR: 'Plans and flies missions, manages fleet, geofences and sites',
  ANALYST: 'Reads everything operational, exports analytics and reports',
  OBSERVER: 'Read-only view of fleet, missions and analytics',
}

export function UsersSettings() {
  const canManage = useCan('users.manage')
  const [users, setUsers] = useState<AdminUser[]>([])
  const [invites, setInvites] = useState<Invitation[]>([])
  const [me, setMe] = useState('')
  const [msg, setMsg] = useState<{ t: string; e?: boolean } | null>(null)
  const [mode, setMode] = useState<'none' | 'create' | 'invite'>('none')
  const [form, setForm] = useState({ email: '', full_name: '', role: 'OBSERVER' as UserRole, password: '' })
  const [inviteLink, setInviteLink] = useState<string | null>(null)
  const [activity, setActivity] = useState<{ user: AdminUser; rows: { id: string; action: string; resource: string; outcome: string; timestamp: string | null }[] } | null>(null)

  const load = () =>
    adminApi.listUsers().then((r) => {
      setUsers(r.users)
      setInvites(r.invitations)
      setMe(r.me)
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

  return (
    <SettingsFrame need="users.view">
      <section className="dm-card" style={{ display: 'grid', gap: '.6rem' }}>
        <div style={{ display: 'flex', gap: '.5rem', alignItems: 'center', flexWrap: 'wrap' }}>
          <div className="dm-card-title" style={{ margin: 0 }}>Users ({users.length})</div>
          {canManage && (
            <span style={{ marginLeft: 'auto', display: 'flex', gap: 4 }}>
              <button type="button" className="dm-btn" onClick={() => setMode(mode === 'invite' ? 'none' : 'invite')} data-testid="user-invite-open"><UserPlus size={14} /> Invite</button>
              <button type="button" className="dm-btn" onClick={() => setMode(mode === 'create' ? 'none' : 'create')} data-testid="user-create-open"><UserPlus size={14} /> Create with password</button>
            </span>
          )}
        </div>
        {mode !== 'none' && (
          <form
            onSubmit={(e) => {
              e.preventDefault()
              if (mode === 'create')
                void run(async () => {
                  await adminApi.createUser(form)
                  setForm({ email: '', full_name: '', role: 'OBSERVER', password: '' })
                  setMode('none')
                }, 'User created')
              else
                void run(async () => {
                  const inv = await adminApi.inviteUser({ email: form.email, full_name: form.full_name, role: form.role })
                  setInviteLink(`${window.location.origin}${inv.accept_path}`)
                  setForm({ email: '', full_name: '', role: 'OBSERVER', password: '' })
                  setMode('none')
                }, 'Invitation created: copy the link now, it is shown only once')
            }}
            style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(13rem, 1fr))', gap: '.6rem', alignItems: 'end' }}
            data-testid="user-form"
          >
            <label className="dm-field"><span>E-mail</span><input className="dm-input" type="email" required value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} data-testid="user-email" /></label>
            <label className="dm-field"><span>Full name</span><input className="dm-input" required={mode === 'create'} value={form.full_name} onChange={(e) => setForm({ ...form, full_name: e.target.value })} data-testid="user-name" /></label>
            <label className="dm-field"><span>Role</span>
              <select className="dm-input" value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value as UserRole })} data-testid="user-role">
                {(Object.keys(ROLE_HELP) as UserRole[]).map((r) => <option key={r} value={r}>{r}</option>)}
              </select>
            </label>
            {mode === 'create' && <label className="dm-field"><span>Password (≥ 10, letters + digits)</span><input className="dm-input" type="password" autoComplete="new-password" required minLength={10} value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} data-testid="user-password" /></label>}
            <button type="submit" className="dm-btn dm-btn--primary" data-testid="user-submit">{mode === 'create' ? 'Create user' : 'Create invitation'}</button>
            <p style={{ gridColumn: '1 / -1', margin: 0, fontSize: '.75rem', opacity: 0.8 }}>{ROLE_HELP[form.role]}</p>
          </form>
        )}
        {inviteLink && (
          <div style={{ display: 'flex', gap: '.5rem', alignItems: 'center', fontSize: '.8rem' }} data-testid="invite-link">
            <code style={{ overflowWrap: 'anywhere' }}>{inviteLink}</code>
            <button type="button" className="dm-btn" onClick={() => void navigator.clipboard?.writeText(inviteLink)}><Copy size={13} /> Copy</button>
            <button type="button" className="dm-btn" onClick={() => setInviteLink(null)}>Hide</button>
          </div>
        )}
        <Msg text={msg?.t ?? null} error={msg?.e} />
        <table className="dm-data-table" data-testid="users-table">
          <thead><tr><th>Name</th><th>E-mail</th><th>Role</th><th>Status</th><th>Last login</th><th /></tr></thead>
          <tbody>
            {users.map((u) => (
              <tr key={u.id} data-testid="user-row" data-email={u.email} style={{ opacity: u.active ? 1 : 0.55 }}>
                <td>{u.full_name}{u.id === me && ' (you)'}</td>
                <td className="dm-mono">{u.email}</td>
                <td>
                  {canManage && u.id !== me ? (
                    <select className="dm-input" aria-label={`Role for ${u.email}`} value={u.role} onChange={(e) => {
                      const role = e.target.value as UserRole
                      if (window.confirm(`Change ${u.email} from ${u.role} to ${role}? Their current sessions will be signed out.`)) void run(() => adminApi.patchUser(u.id, { role }), 'Role changed')
                    }}>
                      {(Object.keys(ROLE_HELP) as UserRole[]).map((r) => <option key={r} value={r}>{r}</option>)}
                    </select>
                  ) : u.role}
                </td>
                <td>{u.active ? 'Active' : `Deactivated${u.deactivated_at ? ` ${new Date(u.deactivated_at).toLocaleDateString()}` : ''}`}</td>
                <td className="dm-mono">{u.last_login ? new Date(u.last_login).toLocaleString() : 'never'}</td>
                <td style={{ whiteSpace: 'nowrap' }}>
                  <button type="button" className="dm-btn" onClick={() => adminApi.userActivity(u.id).then((r) => setActivity({ user: r.user, rows: r.activity })).catch((e) => setMsg({ t: errText(e), e: true }))}>Activity</button>
                  {canManage && u.id !== me && (
                    <>
                      <button type="button" className="dm-btn" data-testid="user-toggle-active" onClick={() => {
                        if (!u.active || window.confirm(`Deactivate ${u.email}? They are signed out immediately.`)) void run(() => adminApi.patchUser(u.id, { active: !u.active }), u.active ? 'User deactivated' : 'User reactivated')
                      }}>{u.active ? 'Deactivate' : 'Reactivate'}</button>
                      <button type="button" className="dm-btn" onClick={() => {
                        const typed = window.prompt(`Permanently delete ${u.email}? Type the e-mail to confirm. (Users with history must be deactivated instead.)`)
                        if (typed) void run(() => adminApi.deleteUser(u.id, typed.trim()), 'User deleted')
                      }}>Delete</button>
                    </>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      {invites.length > 0 && (
        <section className="dm-card">
          <div className="dm-card-title">Invitations</div>
          <table className="dm-data-table">
            <thead><tr><th>E-mail</th><th>Role</th><th>State</th><th>Expires</th><th /></tr></thead>
            <tbody>
              {invites.map((i) => (
                <tr key={i.id}>
                  <td className="dm-mono">{i.email}</td><td>{i.role}</td><td>{i.state}</td><td className="dm-mono">{new Date(i.expires_at).toLocaleString()}</td>
                  <td>{canManage && i.state === 'pending' && <button type="button" className="dm-btn" onClick={() => void run(() => adminApi.revokeInvite(i.id), 'Invitation revoked')}>Revoke</button>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}

      {activity && (
        <section className="dm-card" data-testid="user-activity">
          <div style={{ display: 'flex' }}>
            <div className="dm-card-title">Recent activity · {activity.user.email}</div>
            <button type="button" className="dm-btn" style={{ marginLeft: 'auto' }} onClick={() => setActivity(null)}>Close</button>
          </div>
          <table className="dm-data-table">
            <thead><tr><th>When</th><th>Action</th><th>Resource</th><th>Outcome</th></tr></thead>
            <tbody>
              {activity.rows.length === 0 && <tr><td colSpan={4}>No recorded activity</td></tr>}
              {activity.rows.map((r) => <tr key={r.id}><td className="dm-mono">{r.timestamp ? new Date(r.timestamp).toLocaleString() : ''}</td><td>{r.action}</td><td>{r.resource}</td><td>{r.outcome}</td></tr>)}
            </tbody>
          </table>
        </section>
      )}

      <section className="dm-card">
        <div className="dm-card-title">Roles</div>
        <table className="dm-data-table">
          <tbody>{(Object.keys(ROLE_HELP) as UserRole[]).map((r) => <tr key={r}><td><strong>{r}</strong></td><td>{ROLE_HELP[r]}</td></tr>)}</tbody>
        </table>
      </section>
    </SettingsFrame>
  )
}
