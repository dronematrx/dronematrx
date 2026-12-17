"""Latency of the public WebSocket stream, measured from the outside.

    python scripts/bench_stream.py --url http://localhost:8010 --clients 20 --seconds 60 --out result.json

Opens N authenticated streams, each subscribed to the whole fleet, and measures

* delivery   backend publishes a message (``emitted_at``) -> client has received it
* end_to_end drone telemetry timestamp -> client has received it (includes the platform's own
             pipeline before the stream: simulator, ORCA, link model, NATS)
* events     a mission is created over REST -> every client has the mission.created event; ``from_request``
             starts when the HTTP request is sent, so it includes the REST call itself

Server and clients must run on the same machine (one clock); the clock's resolution is recorded.
Needs an administrator to create the API keys it uses; they are revoked at the end.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import statistics
import sys
import time
from datetime import datetime, timezone

import httpx
import websockets


def epoch(iso: str) -> float:
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()


def summary(ms: list[float]) -> dict:
    if not ms:
        return {"n": 0}
    s = sorted(ms)

    def q(p: float) -> float:
        return round(s[min(len(s) - 1, int(p * len(s)))], 2)
    return {"n": len(s), "mean_ms": round(statistics.fmean(s), 2), "p50_ms": q(.5), "p95_ms": q(.95), "p99_ms": q(.99), "max_ms": round(s[-1], 2),
            "under_100_ms_pct": round(100 * sum(x < 100 for x in s) / len(s), 3)}


class Stats:
    def __init__(self) -> None:
        self.delivery: list[float] = []
        self.end_to_end: list[float] = []
        self.ev_delivery: list[float] = []
        self.ev_request: list[float] = []
        self.sent: dict[str, float] = {}
        self.drones: set[str] = set()
        self.gaps = 0
        self.recording = False


async def client(url: str, key: str, st: Stats, ready: asyncio.Event) -> None:
    async with websockets.connect(url, additional_headers={"X-API-Key": key}, max_queue=None) as ws:
        last = json.loads(await ws.recv())["seq"]
        await ws.send(json.dumps({"action": "subscribe", "channels": ["telemetry", "events"]}))
        async for raw in ws:
            now = time.time()
            m = json.loads(raw)
            st.gaps += m["seq"] != last + 1
            last = m["seq"]
            if m["type"] == "subscribed":
                ready.set()
            elif m["type"] == "ping":
                await ws.send('{"action":"pong"}')
            elif not st.recording:
                continue
            elif m["type"] == "telemetry":
                st.drones.add(m["drone_id"])
                st.delivery.append((now - epoch(m["emitted_at"])) * 1000)
                st.end_to_end.append((now - epoch(m["data"]["timestamp"])) * 1000)
            elif m["type"] == "event" and m["event"] == "mission.created":
                st.ev_delivery.append((now - epoch(m["emitted_at"])) * 1000)
                t0 = st.sent.get(m["data"]["name"])
                if t0:
                    st.ev_request.append((now - t0) * 1000)


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://localhost:8010")
    ap.add_argument("--email", default="admin@dronematrx.com")
    ap.add_argument("--password", default=os.environ.get("DMX_PASSWORD", "DroneMatrx@2026"))  # seeded demo account
    ap.add_argument("--clients", type=int, default=20)
    ap.add_argument("--seconds", type=float, default=60)
    ap.add_argument("--events", type=int, default=30)
    ap.add_argument("--out")
    a = ap.parse_args()
    api, st = a.url + "/api/v1", Stats()
    ws_url = api.replace("http", "ws", 1) + "/stream"
    async with httpx.AsyncClient(timeout=30) as http:
        r = await http.post(a.url + "/auth/login", json={"email": a.email, "password": a.password})
        r.raise_for_status()
        admin = {"Authorization": f"Bearer {r.json()['access_token']}"}
        keys = []
        for i in range(-(-a.clients // 10) + 1):  # 10 streams per key; the last key creates the missions
            r = await http.post(api + "/api-keys", headers=admin, json={"name": f"bench {i}", "role": "OPERATOR", "expires_in_days": 1})
            r.raise_for_status()
            keys.append(r.json()["data"])
        missions: list[str] = []
        tasks: list[asyncio.Task] = []
        try:
            ready = [asyncio.Event() for _ in range(a.clients)]
            tasks = [asyncio.create_task(client(ws_url, keys[i // 10]["api_key"], st, ready[i])) for i in range(a.clients)]
            await asyncio.wait_for(asyncio.gather(*(e.wait() for e in ready)), 30)
            await asyncio.sleep(2)
            st.recording, t0 = True, time.time()
            for i in range(a.events):
                name = f"bench {t0:.0f} {i}"
                st.sent[name] = time.time()
                r = await http.post(api + "/missions", headers={"X-API-Key": keys[-1]["api_key"]}, json={"name": name})
                r.raise_for_status()
                missions.append(r.json()["data"]["id"])
                await asyncio.sleep(a.seconds / a.events)
            elapsed = time.time() - t0
            st.recording = False
            broken = [t for t in tasks if t.done()]
        finally:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            for m in missions:
                await http.delete(f"{a.url}/missions/{m}", headers=admin)
            for k in keys:
                await http.delete(f"{api}/api-keys/{k['id']}", headers=admin)
    res = {
        "measured_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "target": "event to client under 100 ms",
        "environment": {"platform": platform.platform(), "python": platform.python_version(), "cpus": os.cpu_count(),
                        "clock_resolution_ms": time.get_clock_info("time").resolution * 1000, "network": "loopback, server and clients on one machine"},
        "load": {"clients": a.clients, "drones": len(st.drones), "seconds": round(elapsed, 1), "telemetry_messages_per_s": round(len(st.delivery) / elapsed)},
        "delivery": summary(st.delivery), "end_to_end": summary(st.end_to_end), "events": {
            "expected": a.events * a.clients, "delivery": summary(st.ev_delivery), "from_request": summary(st.ev_request)},
        "sequence_gaps": st.gaps, "streams_lost": len(broken)}
    res["passed"] = bool(st.delivery) and res["delivery"]["p99_ms"] < 100 and res["events"]["delivery"].get("p99_ms", 1e9) < 100 \
        and len(st.ev_delivery) == a.events * a.clients and not st.gaps and not broken
    text = json.dumps(res, indent=2)
    print(text)
    if a.out:
        with open(a.out, "w", encoding="utf-8", newline="\n") as f:
            f.write(text + "\n")
    return 0 if res["passed"] else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
