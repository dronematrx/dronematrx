/** Chart tokens (dark mode only: the app is dark). Categorical order validated with the
 * dataviz palette validator against the chart surface #282C35: CVD ΔE ≥ 11.1, normal ≥ 21.1,
 * contrast ≥ 3:1 for slots 1–4. Colour follows the entity, never its rank. */
export const VIZ = {
  surface: '#282C35',
  grid: '#3A3F4B',
  axis: '#555B68',
  ink: '#EFEFEF',
  ink2: '#9C9FAB',
  series: ['#338ced', '#e76624', '#00a888', '#d28e05'] as const,
  critical: '#dc3c3d',
  good: '#0aac23',
  warning: '#fbb315',
}

export function niceMax(v: number): number {
  if (v <= 0 || !Number.isFinite(v)) return 1
  const p = 10 ** Math.floor(Math.log10(v))
  const n = v / p
  return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 2.5 ? 2.5 : n <= 5 ? 5 : 10) * p
}

export function ticks(max: number, count = 4): number[] {
  return Array.from({ length: count + 1 }, (_, i) => (max * i) / count)
}

export function fmtNum(v: number | null | undefined, digits = 2): string {
  if (v == null || !Number.isFinite(v)) return '—'
  if (Math.abs(v) >= 1000) return v.toLocaleString(undefined, { maximumFractionDigits: 0 })
  return v.toLocaleString(undefined, { maximumFractionDigits: digits })
}

export function fmtBucket(iso: string, bucket: 'day' | 'week' | 'month'): string {
  // bucket keys are local midnight in the org time zone, sent with offset: show the date part
  const d = iso.slice(0, 10)
  if (bucket === 'month') return d.slice(0, 7)
  return d.slice(5)
}
