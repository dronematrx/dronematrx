"""Follow live telemetry and events, and survive lost connections.

    pip install requests websockets
    python stream.py
"""
import asyncio
import json
import os

import requests
import websockets

URL = os.environ["DMX_URL"] + "/api/v1"
KEY = {"X-API-Key": os.environ["DMX_API_KEY"]}
last_event: dict[str, str] = {}  # mission id -> time of the newest event we know


def handle_event(e: dict) -> None:
    print(f"{e['occurred_at']}  {e['event']:22} {e['message']}")
    if e["mission_id"]:
        last_event[e["mission_id"]] = e["occurred_at"]


def catch_up() -> None:
    """Events that happened while we were not connected are in the REST API, with the same ids."""
    for mission, after in list(last_event.items()):
        r = requests.get(f"{URL}/missions/{mission}/events", headers=KEY, params={"after": after, "page_size": 100}, timeout=30)
        r.raise_for_status()
        for e in r.json()["data"]:
            handle_event(e)


async def follow() -> None:
    async with websockets.connect(URL.replace("http", "ws", 1) + "/stream", additional_headers=KEY) as ws:
        await ws.send(json.dumps({"action": "subscribe", "id": "main", "channels": ["telemetry", "events"]}))
        async for text in ws:
            m = json.loads(text)
            if m["type"] == "ping":
                await ws.send(json.dumps({"action": "pong"}))
            elif m["type"] == "subscribed":  # from here on nothing is missed
                await asyncio.to_thread(catch_up)
            elif m["type"] == "telemetry":
                d = m["data"]
                print(f"{m['drone_id'][:8]}  {d['latitude']:.5f} {d['longitude']:.5f}  {d['altitude']:5.1f} m  {d['ground_speed']:4.1f} m/s  {d['battery']:.0f} %")
            elif m["type"] == "event":
                handle_event(m)
            elif m["type"] == "error":
                raise SystemExit(m["message"])


async def main() -> None:
    wait = 1
    while True:
        try:
            await follow()
        except websockets.ConnectionClosed as e:
            if e.rcvd and e.rcvd.code == 4401:
                raise SystemExit("The API key is no longer valid")
            wait = 1  # it was connected: try again soon
        except OSError:
            wait = min(wait * 2, 30)
        print(f"disconnected, next attempt in {wait} s")
        await asyncio.sleep(wait)


asyncio.run(main())
