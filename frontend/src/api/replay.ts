import { apiFetch } from './client'
import { API_BASE_URL } from '../lib/env'
import { getAccessToken } from '../lib/tokenStorage'
import type { TrackRow } from '../lib/replaySync'

export type DataSource = 'simulation' | 'hardware' | 'demo' | 'mixed' | 'none' | string

export interface ReplayEvent {
  t: number
  kind: string
  category: string
  severity: 'info' | 'warning' | 'critical'
  drone_id: string | null
  message: string
  details?: Record<string, unknown>
  derived?: boolean
  source?: string
}

export interface ReplayDetection {
  id: string
  t: number
  at: string
  label: string
  confidence: number
  drone_id: string | null
  provider: string
  latitude: number | null
  longitude: number | null
  bbox: Record<string, number>
  review_status: string
  has_thumbnail: boolean
}

export interface ReplayVideoFeed {
  feed_id: string
  drone_id: string
  label: string
  kind: string
  segments: { start: string; start_t: number; duration_s: number }[]
  error: string | null
}

export interface ReplayDataset {
  mission: { id: string; name: string; status: string; type: string | null; execution_mode: string | null; data_source: DataSource; aoi: GeoJSON.Polygon | null }
  time: { t0: string; start: string; end: string; duration_s: number; reference: string; gap_s: number; video_clock_offset_s: number }
  drones: { id: string; name: string; uin: string; source: string; samples: number }[]
  tracks: Record<string, TrackRow[]>
  track_fields: string[]
  events: ReplayEvent[]
  detections: ReplayDetection[]
  geofences: { id: string; name: string; type: string; altitude_max: number | null; altitude_min: number | null; geometry: GeoJSON.Polygon }[]
  video: ReplayVideoFeed[]
}

export type JobStatus = 'queued' | 'running' | 'completed' | 'failed' | 'cancelled'

export interface MissionReport {
  id: string
  mission_id: string
  status: JobStatus
  progress: number
  stage: string | null
  sections: string[]
  data_source: string | null
  error: string | null
  generation_ms: number | null
  artifacts: Record<string, { size: number; content_type: string; sha256: string }>
  created_at: string | null
  completed_at: string | null
}

export interface MediaExport {
  id: string
  mission_id: string
  kind: 'clip' | 'snapshot'
  status: JobStatus
  progress: number
  start_at: string
  end_at: string | null
  params: { t: number; duration_s: number | null; feed_id: string; pip_feed_id: string | null; pip_position: string }
  size_bytes: number | null
  result: { missing?: string[]; pip?: boolean; elapsed_s?: number }
  error: string | null
  filename: string | null
}

export interface SignedLink {
  url: string
  expires_at: number
  artifact: string
}

export const REPORT_SECTIONS = ['summary', 'coverage', 'drones', 'detections', 'incidents', 'battery'] as const

export const getReplay = (missionId: string) => apiFetch<ReplayDataset>(`/missions/${missionId}/replay`, { timeoutMs: 60_000 })

export const listReports = (missionId: string) => apiFetch<MissionReport[]>(`/missions/${missionId}/reports`)
export const getReport = (id: string) => apiFetch<MissionReport>(`/missions/reports/${id}`)
export const createReport = (missionId: string, sections: string[]) =>
  apiFetch<MissionReport>(`/missions/${missionId}/reports`, { method: 'POST', body: { sections } })
export const reportLink = (id: string, artifact: string) =>
  apiFetch<SignedLink>(`/missions/reports/${id}/links`, { method: 'POST', body: { artifact } })

export const listExports = (missionId: string) => apiFetch<MediaExport[]>(`/missions/${missionId}/exports`)
export const getExport = (id: string) => apiFetch<MediaExport>(`/missions/exports/${id}`)
export const createExport = (
  missionId: string,
  body: { kind: 'clip' | 'snapshot'; t: number; duration_s?: number; feed_id: string; pip_feed_id?: string | null; pip_position?: string },
) => apiFetch<MediaExport>(`/missions/${missionId}/exports`, { method: 'POST', body })
export const cancelExport = (id: string) => apiFetch<MediaExport>(`/missions/exports/${id}/cancel`, { method: 'POST' })
export const exportLink = (id: string) => apiFetch<SignedLink>(`/missions/exports/${id}/link`, { method: 'POST' })

/** Fetch one recorded DVR range as a playable blob URL (auth header, so not a plain <video src>). */
export async function fetchRecording(feedId: string, startIso: string, durationS: number): Promise<string> {
  const q = new URLSearchParams({ start: startIso, duration_s: String(Math.max(1, Math.min(600, Math.ceil(durationS)))) })
  const token = getAccessToken()
  const r = await fetch(`${API_BASE_URL}/video/feeds/${feedId}/playback?${q}`, { headers: token ? { Authorization: `Bearer ${token}` } : {} })
  if (!r.ok) throw new Error(r.status === 404 ? 'No recording for this range' : `Recording unavailable (${r.status})`)
  return URL.createObjectURL(await r.blob())
}
