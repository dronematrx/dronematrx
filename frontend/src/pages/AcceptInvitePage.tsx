import { useState, type FormEvent } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { acceptInvite } from '../api/auth'
import { setTokens } from '../lib/tokenStorage'
import { useAuthStore } from '../store/useAuthStore'

const input = { border: 0, borderRadius: 'var(--dm-radius-sm)', padding: '.65rem .8rem', background: 'var(--dm-surface-inset)', color: 'var(--dm-text-on-dark)' }

export function AcceptInvitePage() {
  const [params] = useSearchParams()
  const token = params.get('token') ?? ''
  const navigate = useNavigate()
  const bootstrap = useAuthStore((s) => s.bootstrap)
  const [name, setName] = useState('')
  const [password, setPassword] = useState('')
  const [confirm, setConfirm] = useState('')
  const [error, setError] = useState<string | null>(null)

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    setError(null)
    if (password !== confirm) return setError('Passwords do not match')
    try {
      const res = await acceptInvite(token, password, name.trim() || undefined)
      // the token is single-use; drop it from the address bar and history
      window.history.replaceState(null, '', '/accept-invite')
      setTokens(res.access_token, res.refresh_token)
      await bootstrap()
      navigate('/fleet')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not accept the invitation')
    }
  }

  return (
    <div className="app-shell" style={{ minHeight: '100vh', display: 'grid', placeItems: 'center', background: 'var(--dm-charcoal-950)', color: 'var(--dm-text-on-dark)' }}>
      <form onSubmit={submit} data-testid="accept-invite" style={{ background: 'var(--dm-navy-900)', borderRadius: 'var(--dm-radius-md)', padding: 'var(--dm-space-lg)', width: 'min(24rem, 90vw)', display: 'grid', gap: 'var(--dm-space-md)' }}>
        <h1 style={{ margin: 0, fontSize: '1.3rem', textTransform: 'uppercase', letterSpacing: '.08em' }}>Join Drone Matrx</h1>
        {!token ? (
          <p className="dm-error">This invitation link is incomplete. Ask your administrator for a new one.</p>
        ) : (
          <>
            <p style={{ margin: 0, opacity: 0.75, fontSize: '.85rem' }}>Choose a password to activate your account. Links are single-use and expire after 7 days.</p>
            <label style={{ display: 'grid', gap: '.3rem', fontSize: '.85rem' }}>Full name (optional)<input value={name} onChange={(e) => setName(e.target.value)} style={input} /></label>
            <label style={{ display: 'grid', gap: '.3rem', fontSize: '.85rem' }}>Password (≥ 10 characters, letters and digits)<input type="password" autoComplete="new-password" minLength={10} required value={password} onChange={(e) => setPassword(e.target.value)} style={input} data-testid="invite-password" /></label>
            <label style={{ display: 'grid', gap: '.3rem', fontSize: '.85rem' }}>Confirm password<input type="password" autoComplete="new-password" minLength={10} required value={confirm} onChange={(e) => setConfirm(e.target.value)} style={input} data-testid="invite-confirm" /></label>
            {error && <p role="alert" style={{ color: '#eb6263', fontSize: '.85rem', margin: 0 }}>{error}</p>}
            <button type="submit" className="dm-btn dm-btn--primary" data-testid="invite-submit">Activate account</button>
          </>
        )}
      </form>
    </div>
  )
}
