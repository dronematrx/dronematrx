import { apiFetch } from './client'

export interface SnapshotMission { id: string; name: string; status: string; mission_type: string; execution_mode: string; description: string | null; template: string | null; updated_at: string | null; start_time: string | null; end_time: string | null }
export type OpKind = 'mission_note' | 'mission_update' | 'detection_review'
export interface SyncOp { client_op_id: string; kind: OpKind; occurred_at: string; payload: Record<string, unknown> }
export interface SyncResult { client_op_id: string; status: 'applied' | 'conflict' | 'rejected'; result: Record<string, unknown>; replayed?: boolean }

export const getSnapshot = () => apiFetch<{ generated_at: string; missions: SnapshotMission[] }>('/offline/snapshot')
export const syncOps = (ops: SyncOp[]) => apiFetch<{ results: SyncResult[] }>('/offline/sync', { method: 'POST', body: { ops }, timeoutMs: 60_000 })
