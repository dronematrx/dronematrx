import { describe, expect, it } from 'vitest'
import { ReplayClock, formatT, gaps, interpolate, needsResync, piecesOf, videoPosition, type TrackRow } from '../lib/replaySync'

const row = (t: number, lat: number, lon: number, alt = 10, heading = 0): TrackRow => [t, lat, lon, alt, 5, heading, 90 - t, 'wifi']

describe('replay interpolation (mirror of backend sync.py)', () => {
  const tr = [row(0, 0, 0, 10, 350), row(1, 1, 2, 20, 10), row(10, 5, 5, 30, 10)]
  it('interpolates linearly between samples', () => {
    const p = interpolate(tr, 0.5)!
    expect([p.lat, p.lon, p.alt]).toEqual([0.5, 1, 15])
    expect(p.stale).toBe(false)
  })
  it('takes the short way round for heading', () => {
    expect(interpolate(tr, 0.5)!.heading).toBeCloseTo(0, 6)
  })
  it('holds the last fix inside a telemetry gap and flags it stale', () => {
    const p = interpolate(tr, 5)!
    expect(p.stale).toBe(true)
    expect([p.lat, p.lon]).toEqual([1, 2])
    expect(p.ageS).toBe(4)
  })
  it('returns null outside the recorded range', () => {
    expect(interpolate(tr, -0.1)).toBeNull()
    expect(interpolate(tr, 10.1)).toBeNull()
  })
  it('finds gaps longer than 3.5 s', () => {
    expect(gaps([0, 1, 2, 9, 10])).toEqual([[2, 9]])
  })
  it('stays fast on long tracks (binary search)', () => {
    const big: TrackRow[] = Array.from({ length: 200_000 }, (_, i) => row(i * 0.2, i, i))
    const t0 = performance.now()
    for (let k = 0; k < 10_000; k++) interpolate(big, (k * 3.7) % 39_000)
    expect(performance.now() - t0).toBeLessThan(200)
  })
})

describe('video alignment', () => {
  const segs = [{ start_t: 2, duration_s: 30 }, { start_t: 40, duration_s: 30 }]
  it('maps mission time to segment + offset', () => {
    expect(videoPosition(segs, 10)).toEqual({ index: 0, offset: 8 })
    expect(videoPosition(segs, 35)).toBeNull()
    expect(videoPosition(segs, 45.5)).toEqual({ index: 1, offset: 5.5 })
  })
  it('re-seeks only when drift exceeds 100 ms', () => {
    expect(needsResync(10, segs[0], 8.05)).toBe(false)
    expect(needsResync(10, segs[0], 8.2)).toBe(true)
  })
  it('splits long DVR segments into ≤600 s fetchable pieces with correct clocks', () => {
    const p = piecesOf({ segments: [{ start: '2026-12-01T10:00:00Z', start_t: 5, duration_s: 1500 }] })
    expect(p.map((x) => [x.start_t, x.duration_s])).toEqual([[5, 600], [605, 600], [1205, 300]])
    expect(p[1].startIso).toBe('2026-12-01T10:10:00.000Z')
  })
})

describe('replay clock', () => {
  it('plays, pauses, changes speed and seeks without drift', () => {
    let now = 100
    const c = new ReplayClock(60, () => now)
    c.play()
    now += 10
    expect(c.t).toBe(10)
    c.setSpeed(4)
    now += 2
    expect(c.t).toBe(18)
    c.pause()
    now += 50
    expect(c.t).toBe(18)
    c.seek(55)
    c.play()
    now += 100
    expect(c.t).toBe(60)
    expect(c.ended).toBe(true)
    c.stop()
    expect(c.t).toBe(0)
  })
  it('formats mission time', () => {
    expect(formatT(65)).toBe('1:05')
    expect(formatT(3725)).toBe('1:02:05')
  })
})
