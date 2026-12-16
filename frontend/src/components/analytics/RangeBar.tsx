import { useState } from 'react'
import type { Bucket, DataSource } from '../../api/analytics'
import { customRange, presetRange, suggestedBucket, toDateInput, type Preset } from '../../lib/dateRange'
import type { Filters } from '../../lib/analyticsFilters'

/** All dashboard filters in one row above the charts. */
export function RangeBar({ value, onChange }: { value: Filters; onChange: (f: Filters) => void }) {
  const [from, setFrom] = useState(toDateInput(value.range.start))
  const [to, setTo] = useState(toDateInput(new Date(Date.parse(value.range.end) - 1).toISOString()))
  const [error, setError] = useState<string | null>(null)
  const pickPreset = (p: Preset) => {
    if (p === 'custom') {
      onChange({ ...value, range: { ...value.range, preset: 'custom' } })
      return
    }
    const range = presetRange(p)
    setFrom(toDateInput(range.start))
    setTo(toDateInput(range.end))
    setError(null)
    onChange({ ...value, range, bucket: suggestedBucket(range) })
  }
  const applyCustom = () => {
    const r = customRange(from, to)
    if (typeof r === 'string') return setError(r)
    setError(null)
    onChange({ ...value, range: r, bucket: suggestedBucket(r) })
  }
  return (
    <div style={{ display: 'flex', gap: '.5rem', alignItems: 'end', flexWrap: 'wrap', marginBottom: '1rem' }} data-testid="analytics-filters">
      <div role="group" aria-label="Date range" style={{ display: 'flex', gap: 4 }}>
        {(['7d', '30d', '90d', '365d', 'custom'] as Preset[]).map((p) => (
          <button key={p} type="button" className={`dm-btn ${value.range.preset === p ? 'dm-btn--primary' : ''}`} aria-pressed={value.range.preset === p} onClick={() => pickPreset(p)} data-testid={`range-${p}`}>
            {p === 'custom' ? 'Custom' : p === '365d' ? '1 year' : `${p.slice(0, -1)} days`}
          </button>
        ))}
      </div>
      {value.range.preset === 'custom' && (
        <>
          <label className="dm-field"><span>From</span><input className="dm-input" type="date" value={from} onChange={(e) => setFrom(e.target.value)} data-testid="range-from" /></label>
          <label className="dm-field"><span>To</span><input className="dm-input" type="date" value={to} onChange={(e) => setTo(e.target.value)} data-testid="range-to" /></label>
          <button type="button" className="dm-btn dm-btn--primary" onClick={applyCustom} data-testid="range-apply">Apply</button>
        </>
      )}
      <label className="dm-field">
        <span>Bucket</span>
        <select className="dm-input" value={value.bucket} onChange={(e) => onChange({ ...value, bucket: e.target.value as Bucket })} aria-label="Bucket size">
          <option value="day">Day</option><option value="week">Week</option><option value="month">Month</option>
        </select>
      </label>
      <label className="dm-field">
        <span>Data source</span>
        <select className="dm-input" value={value.source} onChange={(e) => onChange({ ...value, source: e.target.value as DataSource })} aria-label="Data source" data-testid="source-filter">
          <option value="all">All</option><option value="hardware">Real aircraft</option><option value="simulation">Simulation</option><option value="demo">Demo / seeded</option>
        </select>
      </label>
      {error && <p className="dm-error" role="alert" style={{ margin: 0 }}>{error}</p>}
    </div>
  )
}
