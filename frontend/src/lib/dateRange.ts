/** Date-range picker logic (pure, unit tested). Ranges are [start, end) in ISO.
 * Presets end "now"; custom ranges are whole days in the browser's local zone
 * (the server buckets in the organization's time zone). */
export type Preset = '7d' | '30d' | '90d' | '365d' | 'custom'
export interface DateRange { preset: Preset; start: string; end: string }

const DAY = 86_400_000
export const MAX_RANGE_DAYS = 730

export function presetRange(p: Exclude<Preset, 'custom'>, now = new Date()): DateRange {
  const days = { '7d': 7, '30d': 30, '90d': 90, '365d': 365 }[p]
  return { preset: p, start: new Date(now.getTime() - days * DAY).toISOString(), end: now.toISOString() }
}

/** `from`/`to` are yyyy-mm-dd (inclusive). Returns an error string instead of a range when invalid. */
export function customRange(from: string, to: string): DateRange | string {
  const re = /^\d{4}-\d{2}-\d{2}$/
  if (!re.test(from) || !re.test(to)) return 'Pick both dates'
  const s = new Date(`${from}T00:00:00`)
  const e = new Date(`${to}T00:00:00`)
  if (Number.isNaN(s.getTime()) || Number.isNaN(e.getTime())) return 'Invalid date'
  if (e < s) return 'End date is before start date'
  const end = new Date(e.getTime() + DAY) // inclusive end day
  if ((end.getTime() - s.getTime()) / DAY > MAX_RANGE_DAYS) return `Range is limited to ${MAX_RANGE_DAYS} days`
  return { preset: 'custom', start: s.toISOString(), end: end.toISOString() }
}

export function suggestedBucket(r: DateRange): 'day' | 'week' | 'month' {
  const days = (Date.parse(r.end) - Date.parse(r.start)) / DAY
  return days <= 45 ? 'day' : days <= 200 ? 'week' : 'month'
}

export function toDateInput(iso: string): string {
  const d = new Date(iso)
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`
}
