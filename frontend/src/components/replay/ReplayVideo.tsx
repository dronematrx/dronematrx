import { useEffect, useMemo, useRef, useState } from 'react'
import { fetchRecording, type ReplayVideoFeed } from '../../api/replay'
import { needsResync, piecesOf, videoMissionTime, videoPosition } from '../../lib/replaySync'

interface Props {
  feed: ReplayVideoFeed | null
  t: number
  playing: boolean
  speed: number
  onSyncError?: (ms: number | null) => void
}

/** Plays the recorded feed slaved to the replay master clock (re-seeks when > 100 ms off). */
export function ReplayVideo({ feed, t, playing, speed, onSyncError }: Props) {
  const ref = useRef<HTMLVideoElement>(null)
  const pieces = useMemo(() => (feed ? piecesOf(feed) : []), [feed])
  const pos = videoPosition(pieces, t)
  const pieceIdx = pos?.index ?? -1
  const [loaded, setLoaded] = useState<{ idx: number; url: string } | null>(null)
  const [error, setError] = useState<string | null>(null)
  const cache = useRef(new Map<string, string>())

  useEffect(() => () => cache.current.forEach((u) => URL.revokeObjectURL(u)), [])

  useEffect(() => {
    if (!feed || pieceIdx < 0) return
    const p = pieces[pieceIdx]
    const key = `${feed.feed_id}:${p.startIso}`
    const hit = cache.current.get(key)
    if (hit) {
      setLoaded({ idx: pieceIdx, url: hit })
      return
    }
    let live = true
    setError(null)
    fetchRecording(feed.feed_id, p.startIso, p.duration_s)
      .then((url) => {
        cache.current.set(key, url)
        if (live) setLoaded({ idx: pieceIdx, url })
      })
      .catch((e: Error) => live && setError(e.message))
    return () => {
      live = false
    }
  }, [feed, pieces, pieceIdx])

  // keep the element slaved to the master clock
  useEffect(() => {
    const v = ref.current
    if (!v || !loaded || loaded.idx !== pieceIdx || !pos) {
      onSyncError?.(null)
      return
    }
    const seg = pieces[pieceIdx]
    if (v.readyState >= 1 && needsResync(t, seg, v.currentTime)) v.currentTime = pos.offset
    if (v.playbackRate !== speed) v.playbackRate = speed
    if (playing && v.paused) v.play().catch(() => undefined)
    if (!playing && !v.paused) v.pause()
    onSyncError?.(v.readyState >= 1 ? Math.round(Math.abs(videoMissionTime(seg, v.currentTime) - t) * 1000) : null)
  })

  if (!feed) return <Placeholder text="No video feed recorded for this mission" />
  return (
    <div style={{ position: 'relative', background: '#000', aspectRatio: '16 / 9', borderRadius: 'var(--dm-radius-sm)', overflow: 'hidden' }}>
      {loaded && <video ref={ref} src={loaded.url} muted playsInline style={{ width: '100%', height: '100%', objectFit: 'contain', display: pos ? 'block' : 'none' }} data-testid="replay-video" />}
      {!pos && <Overlay text={feed.error ? `Video relay unavailable: ${feed.error}` : 'No video recorded at this moment'} />}
      {pos && error && <Overlay text={error} />}
      {pos && !error && (!loaded || loaded.idx !== pieceIdx) && <Overlay text="Loading recording…" />}
    </div>
  )
}

function Overlay({ text }: { text: string }) {
  return (
    <div style={{ position: 'absolute', inset: 0, display: 'grid', placeItems: 'center', color: 'var(--dm-text-muted, #9aa4b2)', fontSize: '.8rem', textAlign: 'center', padding: '1rem' }}>
      {text}
    </div>
  )
}

function Placeholder({ text }: { text: string }) {
  return (
    <div style={{ aspectRatio: '16 / 9', background: 'var(--dm-surface-inset)', borderRadius: 'var(--dm-radius-sm)', display: 'grid', placeItems: 'center', fontSize: '.8rem', opacity: 0.7 }}>
      {text}
    </div>
  )
}
