import { apiFetch } from './client'
import { downloadAuthorized, qs } from './download'

export type Bucket = 'day' | 'week' | 'month'
export type DataSource = 'all' | 'simulation' | 'hardware' | 'demo'
export interface RangeQuery { start?: string; end?: string; bucket?: Bucket; tz?: string; source?: DataSource }
export interface RangeMeta { start: string; end: string; bucket: Bucket; timezone: string; source: DataSource }
type BySource = Record<string, number>

export interface Kpis {
  range: RangeMeta
  total_missions: { value: number; by_source: BySource }
  completed_missions: { value: number; by_source: BySource }
  failed_missions: { value: number; by_source: BySource; definition: string }
  flight_hours: { value: number; unit: string; by_source: BySource; available: boolean; definition: string }
  distance_km: { value: number; unit: string; available: boolean; definition: string }
  drones_registered: { value: number; by_source: BySource }
  drones_active: { value: number; by_source: BySource; definition: string }
  detections: { value: number; by_review: Record<'pending' | 'accepted' | 'rejected', number> }
  detection_accuracy: { available: boolean; precision: number | null; reviewed: number; recall: null; definition: string }
  battery_health: { available: boolean; average_charge_pct: number | null; average_cycles: number | null; low_battery_events: number; definition: string }
}

export interface Coverage {
  range: RangeMeta
  buckets: { bucket: string; area_km2: number; missions: number; mission_ids: string[]; cumulative_km2: number }[]
  missions: { mission_id: string; name: string; completed_at: string; area_km2: number; source: string }[]
  drones: { drone_id: string; name: string | null; source: string | null; area_km2: number; missions: number }[]
  total_km2: number
  missions_without_area: number
  definition: string
}

export interface Detections {
  range: RangeMeta
  labels: string[]
  by_label: { label: string; count: number; accepted: number; rejected: number; pending: number; mean_confidence: number | null; reviewed_precision: number | null }[]
  confidence_histogram: { from: number; to: number; count: number }[]
  trend: ({ bucket: string; accepted: number; rejected: number; reviewed_precision: number | null } & Record<string, number | string | null>)[]
  models: { model: string; detections: number; accepted: number; rejected: number; reviewed: number; reviewed_precision: number | null; recall: null }[]
  total: number
  definition: string
}

export interface Battery {
  range: RangeMeta
  buckets: string[]
  average_pct: (number | null)[]
  series: { drone_id: string; name: string; source: string; values: (number | null)[] }[]
  drones: { drone_id: string; name: string; source: string; used_pct: number; charged_pct: number; min_pct: number; airborne_h: number; cycles: number; current_pct: number | null; used_pct_per_hour: number | null }[]
  low_battery_events: { id: string; drone_id: string | null; mission_id: string | null; occurred_at: string; message: string }[]
  definition: string
}

export interface TimelineBar {
  kind: 'mission' | 'simulation_run'
  id: string
  mission_id: string
  name: string
  status: string
  source: string
  start: string | null
  end: string | null
  planned_only: boolean
  drones: { drone_id: string | null; name: string }[]
}
export interface Timeline {
  range: RangeMeta
  bars: TimelineBar[]
  recovery_markers: { id: string; kind: string; at: string; mission_id: string | null; drone_id: string | null; message: string }[]
  definition: string
}

export type Chart = 'kpis' | 'coverage' | 'detections' | 'battery' | 'timeline'

const get = <T,>(chart: Chart, q: RangeQuery) => apiFetch<T>(`/analytics/${chart}${qs({ ...q })}`)
export const getKpis = (q: RangeQuery) => get<Kpis>('kpis', q)
export const getCoverage = (q: RangeQuery) => get<Coverage>('coverage', q)
export const getDetections = (q: RangeQuery) => get<Detections>('detections', q)
export const getBattery = (q: RangeQuery) => get<Battery>('battery', q)
export const getTimeline = (q: RangeQuery) => get<Timeline>('timeline', q)

export const exportCsv = (chart: Chart, q: RangeQuery) =>
  downloadAuthorized(`/analytics/${chart}${qs({ ...q, format: 'csv' })}`, `analytics_${chart}.csv`)
