"""Workflow check of the public API against a running server, as an external application sees it.

    python scripts/verify_public_api.py --url http://localhost:8010 --simulate --out result.json

Calls every operation of the OpenAPI document at least once and fails if one is missed. With
--simulate it also flies a real PX4 SITL mission (needs the simhost container) controlled only
through the API, while a WebSocket client follows it. Without it, the simulation steps must be
refused with a documented error. Needs an administrator and one recorded mission (scripts/seed_e2e.py).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone

import httpx
import websockets

AREA = {"type": "Polygon", "coordinates": [[[72.6412, 23.2138], [72.6436, 23.2138], [72.6436, 23.2162], [72.6412, 23.2162], [72.6412, 23.2138]]]}


class Api:
    def __init__(self, http: httpx.AsyncClient, base: str, doc: dict):
        self.http, self.base, self.headers = http, base, {}
        self.ops = {o["operationId"]: (m.upper(), p, o) for p, x in doc["paths"].items() for m, o in x.items()}
        self.called: dict[str, list[int]] = {}

    async def __call__(self, op: str, expect: int | tuple = 200, *, headers: dict | None = None, body=None, params=None, **path):
        method, p, spec = self.ops[op]
        r = await self.http.request(method, self.base + re.sub(r"{(\w+)}", lambda m: str(path[m[1]]), p), headers=headers or self.headers, json=body, params=params)
        self.called.setdefault(op, []).append(r.status_code)
        want = expect if isinstance(expect, tuple) else (expect,)
        assert r.status_code in want, f"{op}: {r.status_code}, expected {want}: {r.text[:400]}"
        assert str(r.status_code) in spec["responses"], f"{op}: status {r.status_code} is not documented"
        assert r.headers.get("x-request-id"), op
        return r.json() if r.headers.get("content-type", "").startswith("application/json") and "download" not in p else r


class Stream:
    """Follows the stream in the background and keeps what arrived."""

    def __init__(self, url: str, key: str):
        self.url, self.key, self.messages, self.ready = url, key, [], asyncio.Event()

    async def run(self) -> None:
        async with websockets.connect(self.url, additional_headers={"X-API-Key": self.key}) as ws:
            await ws.send(json.dumps({"action": "subscribe", "channels": ["telemetry", "events"]}))
            async for raw in ws:
                m = json.loads(raw)
                if m["type"] == "ping":
                    await ws.send('{"action":"pong"}')
                if m["type"] == "subscribed":
                    self.ready.set()
                self.messages.append(m)

    def events(self, mission: str) -> list[str]:
        return [m["event"] for m in self.messages if m["type"] == "event" and m["mission_id"] == mission]

    async def wait(self, mission: str, event: str, timeout: float) -> None:
        end = time.monotonic() + timeout
        while event not in self.events(mission):
            assert time.monotonic() < end, f"no {event} within {timeout:.0f} s; got {self.events(mission)}"
            await asyncio.sleep(0.2)


async def fly(api: Api, s: Stream, mid: str, log, physics: str) -> None:
    async def state(want: str, timeout: float) -> dict:
        end = time.monotonic() + timeout
        while True:
            st = (await api("missionStatus", mission_id=mid))["data"]
            if st["execution_state"] == want:
                return st
            assert st["execution_state"] != "failed" and time.monotonic() < end, f"waiting for {want}: {st}"
            await asyncio.sleep(2)
    r = await api("startMission", 202, mission_id=mid, body={"physics": physics})
    log(f"start accepted: {r['data']['execution_state']}")
    await s.wait(mid, "mission.started", 180)
    await state("running", 60)
    await asyncio.sleep(15)
    flying = {m["drone_id"] for m in s.messages if m["type"] == "telemetry" and m["mission_id"] == mid and m["data"]["altitude"] > 5}
    log(f"airborne drones seen on the stream with this mission id: {len(flying)}")
    assert len(flying) == 2
    if physics == "sih":  # this physics cannot be paused, and the API must say so
        await api("pauseMission", 409, mission_id=mid)
    else:
        await api("pauseMission", mission_id=mid, body={"reason": "verification"})
        await s.wait(mid, "mission.paused", 10)
        await state("paused", 10)
        await api("resumeMission", mission_id=mid)
        await s.wait(mid, "mission.resumed", 10)
        log("paused and resumed")
    st = await state("finished", 900)
    log(f"finished: {st['status']}, {st['tasks_completed']}/{st['tasks_total']} tasks")
    assert st["status"] == "completed"
    await s.wait(mid, "mission.completed", 10)


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://localhost:8010")
    ap.add_argument("--email", default="admin@dronematrx.com")
    ap.add_argument("--password", default=os.environ.get("DMX_PASSWORD", "DroneMatrx@2026"))  # seeded demo account
    ap.add_argument("--simulate", action="store_true")
    ap.add_argument("--physics", choices=("gazebo", "sih"), default="gazebo")
    ap.add_argument("--no-storage", action="store_true", help="object storage is not running: skip waiting for the report file")
    ap.add_argument("--out")
    a = ap.parse_args()
    base, t0, lines = a.url + "/api/v1", time.monotonic(), []

    def log(text: str) -> None:
        lines.append(f"{time.monotonic() - t0:6.1f}s  {text}")
        print(lines[-1], flush=True)
    async with httpx.AsyncClient(timeout=120) as http:
        assert (await http.get(base + "/docs")).status_code == 200
        api = Api(http, base, (await http.get(base + "/openapi.json")).json())
        r = await http.post(a.url + "/auth/login", json={"email": a.email, "password": a.password})
        r.raise_for_status()
        admin = {"Authorization": f"Bearer {r.json()['access_token']}"}

        k = (await api("createKey", 201, headers=admin, body={"name": "verify", "role": "OPERATOR", "expires_in_days": 1}))["data"]
        k2 = (await api("rotateKey", 201, headers=admin, key_id=k["id"]))["data"]
        await api("whoAmI", 401, headers={"X-API-Key": k["api_key"]})
        api.headers = {"X-API-Key": k2["api_key"]}
        me = (await api("whoAmI"))["data"]
        await api("listKeys", headers=admin)
        await api("createKey", 403, body={"name": "no"})
        log(f"API key created and rotated; acting as {me['role']} of {me['organization_name']}")

        s = Stream(base.replace("http", "ws", 1) + "/stream", k2["api_key"])
        task = asyncio.create_task(s.run())
        mids: list[str] = []
        try:
            await asyncio.wait_for(s.ready.wait(), 20)  # events before this moment are only in GET /missions/{id}/events
            await api("getFleet")
            await api("fleetHealth")
            drone = (await api("listDrones", params={"page_size": 5}))["data"][0]
            await api("getDrone", drone_id=drone["id"])
            await api("latestTelemetry", drone_id=drone["id"])
            h = (await api("telemetryHistory", drone_id=drone["id"], params={"max_points": 50}))["data"]
            log(f"fleet read; {h['samples']} recorded samples of {drone['name']} in the last hour")

            recorded = (await api("listMissions", params={"status": "completed", "sort": "-created_at"}))["data"]
            assert recorded, "needs a recorded mission: run scripts/seed_e2e.py"
            rid = recorded[0]["id"]
            det = (await api("listDetections"))["data"]
            assert det, "needs recorded detections: run scripts/seed_e2e.py"
            await api("getDetection", detection_id=det[0]["id"])
            pic = next((d for d in det if d["media"]), None)
            await api("detectionMedia", 200 if pic else 404, detection_id=(pic or det[0])["id"])

            live = (await api("createMission", 201, body={"name": "Verify (live, never flown)"}))["data"]["id"]
            mids.append(live)
            await api("planMission", 422, mission_id=live)
            await api("startMission", 409, mission_id=live)
            for op in ("pauseMission", "resumeMission"):
                await api(op, 409, mission_id=live)
            await api("cancelMission", mission_id=live, body={"reason": "verification"})
            await s.wait(live, "mission.cancelled", 10)
            log("draft mission: created, refused to start, cancelled; events arrived on the stream")

            if a.simulate:
                m = (await api("createMission", 201, body={
                    "name": "Verify: simulated survey", "execution_mode": "simulation", "template": "survey", "area": AREA,
                    "flight": {"altitude_m": 40, "speed_mps": 10}, "drones": {"simulated_count": 2}, "constraints": {"accept_unassigned": True}}))["data"]
                mids.append(m["id"])
                await api("updateMission", mission_id=m["id"], body={"flight": {"altitude_m": 45}})
                plan = (await api("planMission", mission_id=m["id"]))["data"]
                assert plan["ready"], plan["checks"]
                log(f"planned: {plan['assigned_count']}/{plan['task_count']} tasks for 2 drones, about {plan['estimated_duration_s']:.0f} s")
                await fly(api, s, m["id"], log, a.physics)
                rid = m["id"]
            else:
                await api("updateMission", 409, mission_id=live, body={"name": "x"})
            full = (await api("getMission", mission_id=rid))["data"]
            await api("missionStatus", mission_id=rid)
            ev = (await api("missionEvents", mission_id=rid, params={"page_size": 100}))["data"]
            if a.simulate:
                seen = {m["id"] for m in s.messages if m["type"] == "event" and m["mission_id"] == rid and not m["event"].startswith("drone.")}
                assert seen <= {e["id"] for e in ev}, "every streamed mission event must also be in the event list, with the same id"
            log(f"{full['name']}: {len(ev)} recorded events")

            rep = (await api("createReport", 202, mission_id=rid))["data"]
            for _ in range(60):
                rep = (await api("getReport", report_id=rep["id"]))["data"]
                if rep["status"] in ("completed", "failed") or a.no_storage:
                    break
                await asyncio.sleep(2)
            if a.no_storage:
                await api("downloadReport", (409, 503), report_id=rep["id"])
            else:
                assert rep["status"] == "completed", rep
                pdf = await api("downloadReport", report_id=rep["id"], params={"format": "pdf"})
                assert pdf.content[:5] == b"%PDF-"
                log(f"report: {len(rep['files'])} files, PDF {len(pdf.content) // 1024} KiB")
            await api("listReports")
            await api("missionReports", mission_id=rid)
            await api("missionEvents", mission_id=rid, params={"after": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()})
        finally:
            got = (await api("getKey", headers=admin, key_id=k2["id"]))["data"]
            await api("revokeKey", headers=admin, key_id=k2["id"])
            for _ in range(50):
                if task.done():
                    break
                await asyncio.sleep(0.1)
            closed = task.done() and isinstance(task.exception(), websockets.ConnectionClosed) and task.exception().rcvd.code
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            for m in mids:  # a flight that is still running after a failed check is stopped first
                await http.post(f"{base}/missions/{m}/cancel", headers=admin, json={})
                await http.delete(f"{a.url}/missions/{m}", headers=admin)
        assert closed == 4401, f"revoking the key must close its stream (got {closed})"
        log(f"key used {got['request_count']} times, revoked; its stream was closed with 4401")
        missed = sorted(set(api.ops) - set(api.called))
        res = {"verified_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "simulated_flight": a.simulate, "operations": len(api.ops),
               "operations_called": len(api.called), "missed": missed, "statuses": {k: sorted(set(v)) for k, v in sorted(api.called.items())},
               "stream_messages": len(s.messages), "log": lines}
        if a.out:
            with open(a.out, "w", encoding="utf-8", newline="\n") as f:
                f.write(json.dumps(res, indent=2) + "\n")
        print(f"{len(api.called)}/{len(api.ops)} operations called; missed: {missed or 'none'}")
        return 1 if missed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
