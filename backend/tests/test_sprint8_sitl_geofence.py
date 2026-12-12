"""Sprint 8.3 on the real simulator: PX4 v1.15.4 SITL in Gazebo.

The drone hovers, then an exclusion zone is placed around it. The safety
monitor (the same SafetyMonitor.step the 1 Hz service runs) is fed snapshots
built from PX4's own reported state at 1 Hz. It must flag the breach on the
first tick, wait out the grace period, then order RTL. The order goes to PX4
through simhost, and PX4 must actually switch to RTL and fly out of the zone.

Scope: this exercises detection, grace, the RTL decision and PX4's response.
It does not go through CommandService/the WebSocket (that path is covered by
test_sprint8_safety with the kinematic adapter). Marked `gazebo`; reported
NOT RUN when simhost is unavailable.
"""
from __future__ import annotations

import json
import time
import uuid
from pathlib import Path

import pytest

from app.services.safety import monitor as mon
from app.services.safety.zones import ZoneSet
from app.services.simulation.dem import FlatSource
from app.services.simulation.geo import EnuFrame
from app.services.simulation.simhost import SimhostError
from app.services.simulation.world import SpawnRequest, WorldGenerator, cleanup_workspace
from tests.test_sim_gazebo_integration import CLIENT, WORKSPACE, _REASON, wait

pytestmark = [pytest.mark.gazebo] + ([pytest.mark.skip(reason=f"NOT RUN: simulator unavailable ({_REASON})")] if _REASON else [])

LAT0, LON0 = 23.2400, 72.6500
RESULTS = Path(__file__).resolve().parents[2] / "documents" / "sprint8" / "evidence" / "sitl_geofence.json"


def square(lat: float, lon: float, half_m: float, frame: EnuFrame) -> dict:
    x, y = frame.lonlat_to_xy(lon, lat)
    ring = [list(frame.xy_to_lonlat(x + dx, y + dy)) for dx, dy in ((-half_m, -half_m), (half_m, -half_m), (half_m, half_m), (-half_m, half_m), (-half_m, -half_m))]
    return {"type": "Polygon", "coordinates": [ring]}


@pytest.fixture(scope="module")
def bench():
    sid = f"bench-{uuid.uuid4().hex[:6]}"
    tag = sid[6:]
    f = EnuFrame(LAT0, LON0)
    half = 200.0
    ring = [f.xy_to_lonlat(x, y) for x, y in ((-half, -half), (half, -half), (half, half), (-half, half), (-half, -half))]
    aoi = {"type": "Polygon", "coordinates": [[list(p) for p in ring]]}
    lon, lat = f.xy_to_lonlat(0.0, -30.0)
    spawns = [SpawnRequest(f"GF-{tag}-01", f"GF-{tag}-01", lat, lon)]
    world = WorldGenerator(WORKSPACE, uri_root="/workspace").generate(sid, "bench", aoi, spawns, FlatSource(0.0, reason="test bench"))
    body = {"session_id": sid, "world_sdf": f"/workspace/{sid}/world.sdf", "world_name": world.world_name, "origin": world.metadata["frame"]["origin"],
            "seed": 5, "bench": True, "camera": False, "publish": False, "params": {"ground_z": 0.0},
            "drones": [{"uin": s.uin, "drone_id": "", "name": s.name, "pose": s.pose_string()} for s in world.spawns]}
    CLIENT.create_session(body)
    yield {"sid": sid, "fc": world.spawns[0].uin, "frame": f}
    try:
        CLIENT.stop(sid)
    except SimhostError:
        pass
    cleanup_workspace(WORKSPACE, sid)


def px4_snapshot(sid: str, fc: str) -> mon.Snapshot:
    asked = time.perf_counter()  # latency counts the PX4 state fetch, not just the evaluation
    d = CLIENT.status(sid)["drones"][fc]
    t = d.get("truth") or {}
    return mon.Snapshot("gf-drone", "gf-org", fc, "simulation", t.get("lat"), t.get("lon"), t.get("z"),
                        d.get("battery_pct"), bool(d.get("armed")), d.get("mode"), 0.0, 12.0, 25.0, asked)


def test_breach_grace_then_px4_flies_rtl(bench):
    sid, fc, f = bench["sid"], bench["fc"], bench["frame"]
    assert wait(lambda: CLIENT.prearm(sid, fc)["sensors_health"] & 0x10000000, 90), "PX4 pre-arm checks did not pass"
    assert CLIENT.command(sid, fc, "arm_once")["result"] == 0
    assert wait(lambda: CLIENT.status(sid)["drones"][fc]["armed"], 10)
    assert CLIENT.command(sid, fc, "takeoff", {"altitude_m": 20})["result"] == 0
    assert wait(lambda: (CLIENT.status(sid)["drones"][fc]["truth"] or {}).get("z", 0) > 15, 120)
    # Hover 60 m from home: the zone (25 m half-width) is placed around the drone,
    # so home stays outside it and RTL has somewhere to go.
    glon, glat = f.xy_to_lonlat(0.0, 30.0)
    assert CLIENT.command(sid, fc, "goto", {"latitude": glat, "longitude": glon, "altitude_m": 20})["result"] == 0

    def at_hover():
        t = CLIENT.status(sid)["drones"][fc]["truth"]
        return t and abs(f.lonlat_to_xy(t["lon"], t["lat"])[1] - 30.0) < 3.0

    assert wait(at_hover, 120, step=1.0)
    CLIENT.command(sid, fc, "hold")
    time.sleep(2)

    s0 = px4_snapshot(sid, fc)
    zone = {"id": "gf-exc", "name": "SITL exclusion", "type": "exclusion", "geometry": square(s0.lat, s0.lon, 25.0, f),
            "altitude_min": 0, "altitude_max": 100}
    zones = {"gf-org": ZoneSet.from_geojson([zone], max_alt_m=120)}
    policy = {"gf-org": mon.Policy(geofence_action="rtl", geofence_grace_s=5.0)}
    monitor = mon.SafetyMonitor(mon.Settings())

    timeline, t_breach, t_cmd, detect_ms = [], None, None, None
    t_start = time.monotonic()
    while time.monotonic() - t_start < 20 and t_cmd is None:
        tick = time.monotonic()
        s = px4_snapshot(sid, fc)
        events, cmds = monitor.step(tick, [s], zones, policy, {"gf-org": []})
        for e in events:
            timeline.append({"t_s": round(tick - t_start, 2), "event": e.kind, "status": e.response_status, "mode": s.flight_mode})
            if e.kind == "geofence_breach" and t_breach is None:
                t_breach = tick
                detect_ms = (time.perf_counter() - s.received_at) * 1000
        for c in cmds:
            assert c.command == "RTL" and c.reason == "geofence"
            t_cmd = time.monotonic()
            r = CLIENT.command(sid, fc, "rtl")
            timeline.append({"t_s": round(t_cmd - t_start, 2), "event": "rtl_sent", "px4_result": r["result"]})
            assert r["result"] == 0, r
        time.sleep(max(0.0, 1.0 - (time.monotonic() - tick)))

    assert t_breach is not None, "breach never detected"
    assert t_breach - t_start < 1.0, "breach must be flagged on the first tick after the zone appears"
    assert detect_ms < 1000
    assert t_cmd is not None, "monitor never ordered RTL"
    grace = t_cmd - t_breach
    assert 4.5 <= grace <= 7.0, f"RTL after {grace:.1f}s, expected ~5s grace"

    assert wait(lambda: CLIENT.status(sid)["drones"][fc]["mode"] in ("RTL", "AUTO.RTL", "AUTO_RTL"), 10), "PX4 did not enter RTL"
    t_mode = time.monotonic()

    def outside():
        s = px4_snapshot(sid, fc)
        return s.lat is not None and not zones["gf-org"].evaluate(s.lat, s.lon, s.alt)

    assert wait(outside, 90, step=1.0), "drone did not leave the exclusion zone under RTL"
    t_out = time.monotonic()
    RESULTS.parent.mkdir(parents=True, exist_ok=True)
    RESULTS.write_text(json.dumps({
        "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "firmware": "PX4 v1.15.4 SITL (Gazebo)",
        "detect_latency_ms": round(detect_ms, 1), "breach_after_zone_s": round(t_breach - t_start, 2),
        "grace_s": round(grace, 2), "rtl_mode_after_cmd_s": round(t_mode - t_cmd, 2), "left_zone_after_cmd_s": round(t_out - t_cmd, 1),
        "timeline": timeline,
        "scope": "SafetyMonitor.step on PX4-reported state at 1 Hz; RTL sent via simhost, not CommandService",
    }, indent=2))
