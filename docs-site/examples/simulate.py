"""Fly a mission in the simulator from start to report. Needs the simulation host (see Deployment).

    pip install requests
    python simulate.py
"""
import os
import time

import requests

URL = os.environ["DMX_URL"] + "/api/v1"
api = requests.Session()
api.headers["X-API-Key"] = os.environ["DMX_API_KEY"]


def call(method: str, path: str, **kwargs) -> dict:
    r = api.request(method, URL + path, timeout=120, **kwargs)
    if not r.ok:
        raise SystemExit(f"{method} {path}: {r.status_code} {r.json()['error']}")
    return r.json()["data"]


lon, lat, half = 72.6500, 23.2400, 0.0008
mission = call("POST", "/missions", json={
    "name": "API simulated survey",
    "execution_mode": "simulation",
    "template": "survey",
    "area": {"type": "Polygon", "coordinates": [[
        [lon - half, lat - half], [lon + half, lat - half], [lon + half, lat + half], [lon - half, lat + half], [lon - half, lat - half]]]},
    "flight": {"altitude_m": 40, "speed_mps": 10},
    "drones": {"simulated_count": 2},
    "constraints": {"accept_unassigned": True},
})
path = f"/missions/{mission['id']}"

plan = call("POST", f"{path}/plan")
if not plan["ready"]:
    raise SystemExit(plan["checks"])

call("POST", f"{path}/start", json={"physics": "sih"})  # "sih" starts faster; use "gazebo" if you want to pause
while True:
    status = call("GET", f"{path}/status")
    print(f"{status['execution_state']:10} {status['tasks_completed']}/{status['tasks_total']} tasks")
    if status["execution_state"] in ("finished", "failed"):
        break
    time.sleep(10)

report = call("POST", f"{path}/reports")
while report["status"] in ("queued", "running"):
    time.sleep(2)
    report = call("GET", f"/reports/{report['id']}")
pdf = api.get(f"{URL}/reports/{report['id']}/download", params={"format": "pdf"}, timeout=60)
pdf.raise_for_status()
with open("mission_report.pdf", "wb") as f:
    f.write(pdf.content)
print(f"mission {status['status']}, mission_report.pdf saved")
