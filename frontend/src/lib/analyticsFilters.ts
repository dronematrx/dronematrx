import type { Bucket, DataSource } from '../api/analytics'
import { presetRange, suggestedBucket, type DateRange } from './dateRange'

export interface Filters { range: DateRange; bucket: Bucket; source: DataSource }

export function defaultFilters(): Filters {
  const range = presetRange('30d')
  return { range, bucket: suggestedBucket(range), source: 'all' }
}
