/**
 * Mission replay time alignment — mirror of backend app/services/replay/sync.py.
 *
 * One clock: mission time t = seconds since the replay t0 (backend UTC).
 * Map positions are linearly interpolated between telemetry samples, but never
 * across a gap > GAP_S: inside a gap the last position is held and flagged
 * stale. Video is positioned by each recorded segment's wall-clock start (from
 * the DVR), not by frame counting, so map and video share the same clock.
 */

/** Mission states that have (or may have) a recorded flight to replay. */
export const REPLAYABLE = ['active', 'completed', 'aborted']

export const GAP_S = 3.5
export const SYNC_TOLERANCE_S = 0.1 // spec: map and video within 100 ms

/** Track row: [t, lat, lon, alt, speed, heading, soc, link_type] */
export type TrackRow = [number, number, number, number | null, number | null, number | null, number | null, string | null]

export interface Interpolated {
  lat: number
  lon: number
  alt: number | null
  heading: number | null
  soc: number | null
  speed: number | null
  stale: boolean
  ageS: number
}

/** First index i with track[i][0] > t (binary search). */
function upperBound(track: TrackRow[], t: number): number {
  let lo = 0
  let hi = track.length
  while (lo < hi) {
    const mid = (lo + hi) >> 1
    if (track[mid][0] <= t) lo = mid + 1
    else hi = mid
  }
  return lo
}

const lerp = (a: number | null, b: number | null, f: number) => (a == null || b == null ? (a ?? b) : a + (b - a) * f)

function lerpHeading(a: number | null, b: number | null, f: number): number | null {
  if (a == null || b == null) return a ?? b
  const d = ((b - a + 540) % 360) - 180 // shortest way round
  return (a + d * f + 360) % 360
}

export function interpolate(track: TrackRow[], t: number): Interpolated | null {
  if (!track.length || t < track[0][0] || t > track[track.length - 1][0]) return null
  const i = upperBound(track, t)
  const a = track[Math.max(0, i - 1)]
  const b = track[Math.min(i, track.length - 1)]
  if (a === b || b[0] === a[0]) {
    return { lat: a[1], lon: a[2], alt: a[3], heading: a[5], soc: a[6], speed: a[4], stale: false, ageS: t - a[0] }
  }
  if (b[0] - a[0] > GAP_S) {
    return { lat: a[1], lon: a[2], alt: a[3], heading: a[5], soc: a[6], speed: a[4], stale: true, ageS: t - a[0] }
  }
  const f = (t - a[0]) / (b[0] - a[0])
  return {
    lat: a[1] + (b[1] - a[1]) * f,
    lon: a[2] + (b[2] - a[2]) * f,
    alt: lerp(a[3], b[3], f),
    heading: lerpHeading(a[5], b[5], f),
    soc: lerp(a[6], b[6], f),
    speed: lerp(a[4], b[4], f),
    stale: false,
    ageS: t - a[0],
  }
}

export function gaps(times: number[]): [number, number][] {
  const out: [number, number][] = []
  for (let i = 1; i < times.length; i++) if (times[i] - times[i - 1] > GAP_S) out.push([times[i - 1], times[i]])
  return out
}

export interface Segment {
  start_t: number
  duration_s: number
}

/** Which recorded segment covers mission time t, and the offset inside it. null = no video at t. */
export function videoPosition(segments: Segment[], t: number): { index: number; offset: number } | null {
  for (let i = 0; i < segments.length; i++) {
    const s = segments[i]
    if (t >= s.start_t && t < s.start_t + s.duration_s) return { index: i, offset: t - s.start_t }
  }
  return null
}

export const MAX_PIECE_S = 600 // backend playback limit per request

export interface Piece extends Segment {
  startIso: string
}

/** Split DVR segments into ≤600 s pieces, each fetchable on its own (keeps the segment clock). */
export function piecesOf(feed: { segments: { start: string; start_t: number; duration_s: number }[] }): Piece[] {
  const out: Piece[] = []
  for (const s of feed.segments) {
    const startMs = Date.parse(s.start)
    for (let off = 0; off < s.duration_s; off += MAX_PIECE_S) {
      out.push({ start_t: s.start_t + off, duration_s: Math.min(MAX_PIECE_S, s.duration_s - off), startIso: new Date(startMs + off * 1000).toISOString() })
    }
  }
  return out
}

/** Mission time shown by a video element playing segment `seg` at `currentTime`. */
export const videoMissionTime = (seg: Segment, currentTime: number) => seg.start_t + currentTime

/** Should the player re-seek the video to stay within tolerance of the master clock? */
export function needsResync(clockT: number, seg: Segment, currentTime: number, tolerance = SYNC_TOLERANCE_S): boolean {
  return Math.abs(videoMissionTime(seg, currentTime) - clockT) > tolerance
}

/** Master replay clock: wall-time based, so playback speed and pauses never drift. */
export class ReplayClock {
  private anchorT = 0
  private anchorWall = 0
  playing = false
  speed = 1
  duration: number
  private now: () => number
  constructor(duration: number, now: () => number = () => performance.now() / 1000) {
    this.duration = duration
    this.now = now
  }
  get t(): number {
    if (!this.playing) return this.anchorT
    const t = this.anchorT + (this.now() - this.anchorWall) * this.speed
    return Math.min(t, this.duration)
  }
  play() {
    if (this.playing) return
    if (this.anchorT >= this.duration) this.anchorT = 0
    this.anchorWall = this.now()
    this.playing = true
  }
  pause() {
    this.anchorT = this.t
    this.playing = false
  }
  stop() {
    this.playing = false
    this.anchorT = 0
  }
  seek(t: number) {
    this.anchorT = Math.max(0, Math.min(this.duration, t))
    this.anchorWall = this.now()
  }
  setSpeed(s: number) {
    this.anchorT = this.t
    this.anchorWall = this.now()
    this.speed = s
  }
  get ended() {
    return this.t >= this.duration
  }
}

export function formatT(t: number): string {
  const s = Math.max(0, Math.floor(t))
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  const ss = String(s % 60).padStart(2, '0')
  return h ? `${h}:${String(m).padStart(2, '0')}:${ss}` : `${m}:${ss}`
}
