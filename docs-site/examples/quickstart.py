"""First steps with the Drone MatrX API: who am I, what can fly, plan a mission.

    pip install requests
    export DMX_URL=http://localhost:8000 DMX_API_KEY=dmx_...     # a key with the role OPERATOR
    python quickstart.py
"""
import os

import requests

URL = os.environ["DMX_URL"] + "/api/v1"
api = requests.Session()
api.headers["X-API-Key"] = os.environ["DMX_API_KEY"]


def call(method: str, path: str, **kwargs) -> dict:
    r = api.request(method, URL + path, timeout=60, **kwargs)
    if not r.ok:
        raise SystemExit(f"{method} {path}: {r.status_code} {r.json()['error']}")
    return r.json()


me = call("GET", "/me")["data"]
print(f"Connected to {me['organization_name']} as {me['role']}")

drones = call("GET", "/drones", params={"connection_status": "connected", "sort": "-battery"})["data"]
for d in drones:
    print(f"  {d['name']:10} {d['battery']:5.1f} %  {d['status']}")

# A square of about 250 m. GeoJSON order is longitude, latitude.
lon, lat, half = 72.6429, 23.2156, 0.0012
area = {"type": "Polygon", "coordinates": [[
    [lon - half, lat - half], [lon + half, lat - half], [lon + half, lat + half], [lon - half, lat + half], [lon - half, lat - half]]]}

mission = call("POST", "/missions", json={
    "name": "API quick start",
    "template": "survey",
    "area": area,
    "flight": {"altitude_m": 60, "speed_mps": 8},
    "drones": {"drone_ids": [d["id"] for d in drones]},  # the planner leaves out those without a camera
    "constraints": {"accept_unassigned": True},
})["data"]
print(f"Mission {mission['id']} is a {mission['status']}")

plan = call("POST", f"/missions/{mission['id']}/plan")["data"]
print(f"Plan: {plan['assigned_count']} of {plan['task_count']} tasks assigned, ready to start: {plan['ready']}")
for a in plan["assignments"]:
    print(f"  {a['drone_name']:10} {a['task_count']:3} tasks  {a['distance_m'] / 1000:.1f} km  battery at the end {a['battery_end_pct']:.0f} %")
for c in plan["checks"]:
    print(f"  [{c['severity']}] {c['message']}")

cancelled = call("POST", f"/missions/{mission['id']}/cancel", json={"reason": "quick start finished"})["data"]
print(f"Mission is now {cancelled['status']}")
