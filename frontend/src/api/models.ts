import { apiFetch, ApiError, errorMessage } from './client'
import { API_BASE_URL } from '../lib/env'
import { getAccessToken } from '../lib/tokenStorage'

export type ModelStatus = 'uploaded' | 'validating' | 'validation_failed' | 'simulation_validated' | 'ready_for_deployment' | 'deployed' | 'disabled'

export interface SimValidation {
  passed: boolean
  at: string
  frame_source: string
  frames: number
  reason?: string
  detail?: string
  detections_by_label?: Record<string, number>
  benchmark?: { fps: number; load_ms: number; providers: string[]; total_ms: { p50: number; p95: number } }
  host_note?: string
}

export interface MlModel {
  id: string
  name: string
  version: number
  task: 'detection' | 'classification'
  output_format: string
  original_filename: string
  sha256: string
  size_bytes: number
  bundled: boolean
  status: ModelStatus
  confidence_threshold: number
  labels: string[]
  contract: { input_shape?: number[]; output_shape?: (number | string)[]; opset?: number; producer?: string; notes?: string[] }
  validation: {
    structural?: { passed: boolean; reason?: string; detail?: string; load_ms?: number; providers?: string[] }
    simulation?: SimValidation
    approval?: { by: string; at: string }
    license?: string
    source?: string
  }
  deployment: { targets?: string[]; hardware_targets?: string[]; deployed_at?: string; hardware_note?: string | null }
  created_at: string | null
}

export interface RuntimeInfo {
  onnxruntime: string
  available_providers: string[]
  selected: string[]
  target: string
  skipped: string[]
  crop_stress: { status: string; reason: string; required_labels: string[] }
  upload_limit_mb: number
}

export const listModels = () => apiFetch<MlModel[]>('/models')
export const runtimeInfo = () => apiFetch<RuntimeInfo>('/models/runtime')
export const validateModel = (id: string) => apiFetch<MlModel>(`/models/${id}/validate`, { method: 'POST', timeoutMs: 180_000 })
export const approveModel = (id: string) => apiFetch<MlModel>(`/models/${id}/approve`, { method: 'POST' })
export const deployModel = (id: string, droneIds: string[], allowHardware: boolean) =>
  apiFetch<MlModel>(`/models/${id}/deploy`, { method: 'POST', body: { drone_ids: droneIds, allow_hardware: allowHardware } })
export const disableModel = (id: string) => apiFetch<MlModel>(`/models/${id}/disable`, { method: 'POST' })
export const enableModel = (id: string) => apiFetch<MlModel>(`/models/${id}/enable`, { method: 'POST' })
export const deleteModel = (id: string) => apiFetch<void>(`/models/${id}`, { method: 'DELETE' })
export const setThreshold = (id: string, value: number) => apiFetch<MlModel>(`/models/${id}`, { method: 'PATCH', body: { confidence_threshold: value } })

/** Multipart upload (apiFetch is JSON-only). */
export async function uploadModel(file: File, name: string, task: string, labels: string, threshold: number): Promise<MlModel> {
  const fd = new FormData()
  fd.append('file', file)
  fd.append('name', name)
  if (task) fd.append('task', task)
  if (labels.trim()) fd.append('labels', labels)
  fd.append('confidence_threshold', String(threshold))
  const token = getAccessToken()
  const r = await fetch(`${API_BASE_URL}/models`, { method: 'POST', body: fd, headers: token ? { Authorization: `Bearer ${token}` } : {} })
  const data = await r.json().catch(() => null)
  if (!r.ok) throw new ApiError(r.status, errorMessage(data, `Upload failed (${r.status})`), (data as { code?: string } | null)?.code ?? null)
  return data as MlModel
}
