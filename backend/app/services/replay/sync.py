"""Time alignment for replay.

One reference clock: *mission time* t (seconds since the mission window
start t0, backend UTC). Every stream is mapped onto it independently —
telemetry, detections, events and video never assume identical timestamps.

* Telemetry (1 Hz, may have gaps): linear interpolation between the two
  bracketing samples; never interpolated across a gap > GAP_S (the last
  known sample is held and flagged `stale`), and nothing is extrapolated
  past the last sample.
* Video: each recorded segment has its own wall-clock start (media relay
  clock). The relay→backend clock offset is applied, then
  video_seconds = t - (segment_start - t0). Times not covered by a segment
  return None (missing video, shown as "no recording").
The frontend mirrors these functions (frontend/src/lib/replaySync.ts).
"""
from __future__ import annotations

import bisect
import math
from dataclasses import dataclass

GAP_S = 3.5  # > 3 missed 1 Hz samples = a data gap


@dataclass
class Sample:
    t: float
    lat: float
    lon: float
    alt: float
    heading: float = 0.0
    soc: float | None = None
    speed: float | None = None


@dataclass
class Interpolated:
    lat: float
    lon: float
    alt: float
    heading: float
    soc: float | None
    stale: bool  # True inside a data gap: position is the last known sample
    age_s: float  # seconds since the sample the position is based on


def _lerp_heading(a: float, b: float, f: float) -> float:
    d = ((b - a + 540) % 360) - 180
    return (a + d * f) % 360


def interpolate(track: list[Sample], t: float, gap_s: float = GAP_S) -> Interpolated | None:
    """Position at mission time t, or None before the first sample / after the last."""
    if not track or t < track[0].t or t > track[-1].t:
        return None
    times = [s.t for s in track]
    i = bisect.bisect_right(times, t) - 1
    a = track[i]
    if i == len(track) - 1 or a.t == t:
        return Interpolated(a.lat, a.lon, a.alt, a.heading, a.soc, False, t - a.t)
    b = track[i + 1]
    if b.t - a.t > gap_s:
        return Interpolated(a.lat, a.lon, a.alt, a.heading, a.soc, True, t - a.t)
    f = (t - a.t) / (b.t - a.t)
    soc = a.soc + (b.soc - a.soc) * f if a.soc is not None and b.soc is not None else a.soc
    return Interpolated(a.lat + (b.lat - a.lat) * f, a.lon + (b.lon - a.lon) * f, a.alt + (b.alt - a.alt) * f,
                        _lerp_heading(a.heading, b.heading, f), soc, False, min(t - a.t, b.t - t))


def gaps(times: list[float], gap_s: float = GAP_S) -> list[tuple[float, float]]:
    return [(a, b) for a, b in zip(times, times[1:]) if b - a > gap_s]


@dataclass
class Segment:
    start_t: float  # mission time the segment starts at (offset already applied)
    duration_s: float


def video_position(segments: list[Segment], t: float) -> tuple[int, float] | None:
    """(segment index, seconds into that segment) for mission time t, or None if no video covers t."""
    for i, s in enumerate(segments):
        if s.start_t <= t < s.start_t + s.duration_s:
            return i, t - s.start_t
    return None


def segment_from_relay(start_epoch_s: float, duration_s: float, t0_epoch_s: float, relay_offset_s: float = 0.0) -> Segment:
    """relay_offset_s = relay_clock - backend_clock (positive: the relay runs ahead)."""
    return Segment(start_epoch_s - relay_offset_s - t0_epoch_s, duration_s)


def sync_error_s(map_t: float, video_t_in_segment: float, segment: Segment) -> float:
    """Signed difference between the mission time the map shows and the mission time the video frame represents."""
    return map_t - (segment.start_t + video_t_in_segment)


def finite(x: float | None) -> bool:
    return x is not None and math.isfinite(x)
