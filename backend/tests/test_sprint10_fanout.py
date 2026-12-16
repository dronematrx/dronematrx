"""Sprint 9.3 / 10.3 D: telemetry and drone events only reach the drone's organization;
telemetry is batched without losing samples or timestamps; buffers are bounded."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

from app.schemas.telemetry import TelemetryUpdate
from app.services.telemetry.manager import TelemetryManager
from app.websocket.connection_manager import ConnectionManager
from app.websocket.fanout import DroneOrgIndex, TelemetryBatcher, filter_for_org


class Sock:
    def __init__(self):
        self.msgs: list[str] = []

    async def accept(self):
        pass

    async def send_text(self, m):
        self.msgs.append(m)

    async def close(self, code=1000):
        pass


def _idx(mapping):
    i = DroneOrgIndex(None)
    for d, o in mapping.items():
        i.set(d, o)
    return i


def _upd(drone, t, lat=1.0):
    return TelemetryUpdate(drone_id=drone, latitude=lat, longitude=1, altitude=10, battery=80, heading=0, speed=5, flight_mode="AUTO",
                           gps_status="3D_FIX", armed=True, link_quality=1, status="online", timestamp=t)


def test_telemetry_is_org_scoped_and_batched_without_losing_samples():
    async def run():
        cm = ConnectionManager()
        a, b, c = Sock(), Sock(), Sock()
        await cm.connect(a, "org-a", "u1", "OPERATOR")
        await cm.connect(b, "org-b", "u2", "OPERATOR")
        await cm.connect(c, "org-a", "u3", "OBSERVER")
        tm = TelemetryManager(provider=None, connection_manager=cm, session_factory=None)
        tm._persist = lambda u: None
        tm._drain = lambda: asyncio.sleep(0)
        tm.org_index = _idx({"d-a1": "org-a", "d-a2": "org-a", "d-b1": "org-b"})
        tm.batcher = TelemetryBatcher(cm, interval_ms=50)
        t0 = datetime.now(timezone.utc)
        for k in range(10):  # 10 Hz for 1 s, 3 drones
            for d in ("d-a1", "d-a2", "d-b1"):
                await tm._on_update(_upd(d, t0 + timedelta(milliseconds=100 * k), lat=k))
        await tm._on_update(_upd("d-unknown", t0))
        await tm.batcher.flush()
        return a, b, c, tm

    a, b, c, tm = asyncio.run(run())
    import json
    got_a = [json.loads(m) for m in a.msgs]
    got_b = [json.loads(m) for m in b.msgs]
    assert all(m["type"] == "telemetry_batch" for m in got_a + got_b)
    samples_a = [s for m in got_a for s in m["data"]]
    samples_b = [s for m in got_b for s in m["data"]]
    assert {s["drone_id"] for s in samples_a} == {"d-a1", "d-a2"} and len(samples_a) == 20  # every sample kept
    assert {s["drone_id"] for s in samples_b} == {"d-b1"} and len(samples_b) == 10
    assert len(got_a) < len(samples_a)  # batched: fewer messages than samples
    ts = [s["timestamp"] for s in samples_a if s["drone_id"] == "d-a1"]
    assert ts == sorted(ts) and len(set(ts)) == 10  # per-sample timestamps preserved
    assert c.msgs == a.msgs  # every client of the org gets the same stream
    assert tm.unrouted == 1  # an unknown drone is never broadcast to everyone


def test_batch_buffer_is_bounded_and_counts_drops():
    async def run():
        cm = ConnectionManager()
        s = Sock()
        await cm.connect(s, "org", "u", "OPERATOR")
        bt = TelemetryBatcher(cm, interval_ms=1000, max_per_org=5)
        for i in range(8):
            await bt.add("org", {"i": i})
        await bt.flush()
        return s, bt
    s, bt = asyncio.run(run())
    import json
    data = json.loads(s.msgs[0])["data"]
    assert [d["i"] for d in data] == [3, 4, 5, 6, 7] and bt.stats["dropped"] == 3  # newest kept


def test_multi_drone_snapshots_are_filtered_per_org():
    idx = _idx({"a": "o1", "b": "o2"})
    snap = {"drones": [{"drone_id": "a", "v": 1}, {"drone_id": "b", "v": 2}], "events": [{"drones": ["a", "b"]}, {"drones": ["a"]}],
            "transports": {"wifi": {}}, "count": 2}
    o1 = filter_for_org(snap, "o1", idx)
    assert o1["drones"] == [{"drone_id": "a", "v": 1}] and o1["events"] == [{"drones": ["a"]}] and o1["transports"] == {"wifi": {}}
    assert filter_for_org(snap, "o2", idx)["drones"] == [{"drone_id": "b", "v": 2}]


def test_role_and_user_targeting():
    async def run():
        cm = ConnectionManager()
        admin, op, obs, other = Sock(), Sock(), Sock(), Sock()
        await cm.connect(admin, "o", "ua", "ADMIN")
        await cm.connect(op, "o", "uo", "OPERATOR")
        await cm.connect(obs, "o", "ub", "OBSERVER")
        await cm.connect(other, "x", "ux", "ADMIN")
        await cm.broadcast_json({"n": 1}, organization_id="o", roles=frozenset({"ADMIN", "OPERATOR"}))
        await cm.broadcast_json({"n": 2}, organization_id="o", user_id="ub")
        return admin, op, obs, other
    admin, op, obs, other = asyncio.run(run())
    assert len(admin.msgs) == 1 and len(op.msgs) == 1 and obs.msgs == ['{"n": 2}'] and other.msgs == []
