"""Sprint 8.3 geofence enforcement + 8.4 safe landing sites / recovery policies."""
from __future__ import annotations

import time
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.models import AuditLog, Organization, User
from app.models.sprint7_8 import FlightEvent
from app.services.safety import monitor as mon
from app.services.safety.zones import Site, ZoneSet, nearest_feasible, usable_range_m
from tests.conftest import _make_user, auth_headers
from tests.s78_support import LAT0, LON0, add_exclusion, make_drone, square

D = 1 / 111_320  # ~1 m of latitude in degrees


def zoneset(*extra) -> ZoneSet:
    rows = [{"id": "inc", "name": "Ops area", "type": "inclusion", "geometry": square(LAT0, LON0, 500), "altitude_min": 0, "altitude_max": 100},
            {"id": "exc", "name": "School", "type": "exclusion", "geometry": square(LAT0 + 200 * D, LON0, 40), "altitude_min": 0, "altitude_max": 60},
            {"id": "nfz", "name": "Helipad", "type": "nfz", "geometry": square(LAT0 - 200 * D, LON0, 40), "altitude_min": 0, "altitude_max": 120}]
    return ZoneSet.from_geojson(rows + list(extra), max_alt_m=120)


def snap(lat=LAT0, lon=LON0, alt=40.0, age=0.2, source="simulation", mode="AUTO", battery=80.0, armed=True, rx=None) -> mon.Snapshot:
    return mon.Snapshot("d1", "o1", "SIM-01", source, lat, lon, alt, battery, armed, mode, age, 12.0, 25.0, rx)


def monitor(**kw) -> mon.SafetyMonitor:
    return mon.SafetyMonitor(mon.Settings(**{"grace_default_s": 5.0, "max_age_s": 3.0, "auto_rth_sim": True, "auto_rth_hardware": False, **kw}))


def run(m, t, s, zones=None, policy=None, sites=None):
    return m.step(t, [s], {"o1": zones or zoneset()}, {"o1": policy or mon.Policy()}, {"o1": sites or []})


# ------------------------------------------------------------------ zone evaluation


def test_zone_evaluation_kinds():
    z = zoneset()
    assert z.evaluate(LAT0, LON0, 40) == []
    assert [v.kind for v in z.evaluate(LAT0 + 200 * D, LON0, 40)] == ["exclusion"]
    assert z.evaluate(LAT0 + 200 * D, LON0, 80) == []  # above the exclusion band (0–60 m)
    assert [v.kind for v in z.evaluate(LAT0 - 200 * D, LON0, 110)] == ["nfz", "altitude_ceiling"]  # NFZ is a full column
    assert [v.kind for v in z.evaluate(LAT0 + 900 * D, LON0, 40)] == ["outside_inclusion"]
    assert [v.kind for v in z.evaluate(LAT0, LON0, 101)] == ["altitude_ceiling"]  # inclusion ceiling 100 m
    assert z.evaluate(LAT0, LON0, 100.4) == []  # baro tolerance


def test_zone_check_is_fast():
    z = zoneset()
    t = time.perf_counter()
    for i in range(10_000):
        z.evaluate(LAT0 + (i % 400 - 200) * D, LON0, 40)
    assert (time.perf_counter() - t) / 10_000 < 0.0005  # < 0.5 ms per drone check


# ------------------------------------------------------------------ geofence state machine


def test_breach_detected_on_first_tick_then_rth_after_grace():
    m = monitor()
    out = SimpleNamespace(lat=LAT0 + 200 * D)
    assert run(m, 0.0, snap()) == ([], [])
    ev, cmd = run(m, 1.0, snap(lat=out.lat, rx=0.6))  # first fresh violating frame → detected this tick
    assert [e.kind for e in ev] == ["geofence_breach"] and not cmd
    assert ev[0].response_status == "grace_period" and ev[0].geofence_id == "exc" and ev[0].details["detection_latency_s"] <= 1.0
    for t in (2.0, 3.0, 4.0, 5.0):
        assert run(m, t, snap(lat=out.lat)) == ([], [])  # inside the 5 s grace: no command
    ev, cmd = run(m, 6.0, snap(lat=out.lat))
    assert [c.command for c in cmd] == ["RTL"] and ev[0].response_status == "rth_commanding"
    assert run(m, 7.0, snap(lat=out.lat, mode="RTL")) == ([], [])  # returning: no duplicate command
    ev, _ = run(m, 20.0, snap(mode="RTL"))
    assert ev[0].kind == "geofence_breach_cleared" and ev[0].response_status == "resolved"


def test_returning_inside_grace_clears_without_command():
    m = monitor()
    run(m, 0.0, snap(lat=LAT0 + 200 * D))
    ev, cmd = run(m, 3.0, snap())
    assert not cmd and ev[0].response_status == "cleared_in_grace"


def test_stale_telemetry_never_triggers_action():
    m = monitor()
    run(m, 0.0, snap(lat=LAT0 + 200 * D))  # breach, grace starts
    ev, cmd = run(m, 6.0, snap(lat=LAT0 + 200 * D, age=4.0))  # grace expired, but the position is 4 s old
    assert not cmd and [e.kind for e in ev] == ["geofence_unverifiable"]
    assert run(m, 7.0, snap(lat=LAT0 + 200 * D, age=5.0)) == ([], [])  # warned once, not every tick
    ev, cmd = run(m, 8.0, snap(lat=LAT0 + 200 * D, age=0.3))  # fresh again → verify, then respond
    assert [e.kind for e in ev][:1] == ["geofence_verified"] and [c.command for c in cmd] == ["RTL"]


def test_hardware_is_alert_only_by_default():
    m = monitor()
    run(m, 0.0, snap(lat=LAT0 + 200 * D, source="hardware"))
    ev, cmd = run(m, 5.0, snap(lat=LAT0 + 200 * D, source="hardware"))
    assert not cmd and ev[0].response_status == "alert_only" and "pilot must act" in ev[0].message
    m2 = monitor(auto_rth_hardware=True)
    run(m2, 0.0, snap(lat=LAT0 + 200 * D, source="hardware"))
    assert [c.command for c in run(m2, 5.0, snap(lat=LAT0 + 200 * D, source="hardware"))[1]] == ["RTL"]


def test_alert_only_policy_and_custom_grace():
    m = monitor()
    pol = mon.Policy(geofence_action="alert_only", geofence_grace_s=2.0)
    run(m, 0.0, snap(lat=LAT0 + 200 * D), policy=pol)
    ev, cmd = run(m, 2.0, snap(lat=LAT0 + 200 * D), policy=pol)
    assert not cmd and ev[0].response_status == "alert_only"


def test_rth_retries_are_bounded():
    m = monitor()
    out = LAT0 + 200 * D
    run(m, 0.0, snap(lat=out))
    cmds = []
    for t in range(5, 60):
        cmds += run(m, float(t), snap(lat=out))[1]  # command refused / ignored: still outside, not returning
    assert len(cmds) == mon.MAX_ATTEMPTS


def test_on_ground_nothing_is_enforced():
    m = monitor()
    assert run(m, 0.0, snap(lat=LAT0 + 200 * D, alt=0.0, armed=False)) == ([], [])


# ------------------------------------------------------------------ link loss and low battery


def sites():
    return [Site("s1", "North pad", LAT0 + 100 * D, LON0, "primary"), Site("s2", "Far field", LAT0 + 400 * D, LON0, "secondary"),
            Site("s3", "Helipad", LAT0 - 200 * D, LON0, "primary")]  # s3 is inside the NFZ


def test_low_battery_diverts_to_nearest_feasible_site_then_lands():
    m = monitor()
    ev, cmd = run(m, 0.0, snap(battery=28.0), sites=sites())
    assert [e.kind for e in ev] == ["battery_low", "safe_site_selected"]
    assert cmd[0].command == "GOTO" and cmd[0].params["latitude"] == pytest.approx(LAT0 + 100 * D)
    ev, cmd = run(m, 30.0, snap(lat=LAT0 + 97 * D, battery=25.0), sites=sites())  # 3 m away
    assert [c.command for c in cmd] == ["LAND"] and ev[0].kind == "safe_site_arrival"
    ev, _ = run(m, 60.0, snap(lat=LAT0 + 100 * D, alt=0.0, armed=False, battery=24.0), sites=sites())
    assert ev[0].kind == "safe_site_landed"


def test_low_battery_without_feasible_site_falls_back_to_rtl():
    m = monitor()
    ev, cmd = run(m, 0.0, snap(battery=28.0), sites=[Site("s3", "Helipad", LAT0 - 200 * D, LON0, "primary")])
    assert [c.command for c in cmd] == ["RTL"] and ev[-1].kind == "safe_site_unavailable" and ev[-1].response_status == "fallback_rtl"


def test_link_loss_alerts_and_policy_applies_on_recovery():
    m = monitor()
    pol = mon.Policy(link_loss_timeout_s=10)
    run(m, 0.0, snap(), policy=pol, sites=sites())
    ev, cmd = run(m, 1.0, snap(age=12.0), policy=pol, sites=sites())
    kinds = [e.kind for e in ev]
    assert "link_lost" in kinds and not cmd
    lost = next(e for e in ev if e.kind == "link_lost")
    assert lost.response_status == "vehicle_failsafe" and lost.details["nearest_site"]["site"]["id"] == "s1"
    ev, cmd = run(m, 2.0, snap(age=0.2), policy=pol, sites=sites())
    assert "link_restored" in [e.kind for e in ev] and [c.command for c in cmd] == ["GOTO"]


# ------------------------------------------------------------------ site selection


def test_nearest_feasible_rules():
    z = zoneset()
    c = nearest_feasible(LAT0, LON0, sites(), z, range_m=None, cruise_mps=8)
    assert c.site.id == "s1" and "range unknown" in c.reason
    assert c.rejected == []  # nearest-first: farther sites are not even examined
    c = nearest_feasible(LAT0 - 150 * D, LON0, sites(), z, range_m=None, cruise_mps=8)  # Helipad (in the NFZ) is now nearest
    assert c.site.id == "s1" and {r["id"]: r["reason"] for r in c.rejected}["s3"].startswith("inside nfz")
    c = nearest_feasible(LAT0, LON0, sites(), z, range_m=50, cruise_mps=8)  # nothing within 50 m
    assert c.site is None and "no feasible" in c.reason
    # a site whose direct path crosses the NFZ is rejected
    beyond = Site("s4", "Behind helipad", LAT0 - 300 * D, LON0, "primary")
    c = nearest_feasible(LAT0, LON0, [beyond], z, None, 8)
    assert c.site is None and "crosses no-fly zone" in c.rejected[0]["reason"]
    # emergency-only sites only when nothing else is feasible
    emerg = Site("e1", "Car park", LAT0 + 50 * D, LON0, "emergency_only")
    assert nearest_feasible(LAT0, LON0, [emerg, sites()[0]], z, None, 8).site.id == "s1"
    assert nearest_feasible(LAT0, LON0, [emerg], z, None, 8).site.id == "e1"
    assert nearest_feasible(LAT0, LON0, [emerg], z, None, 8, allow_emergency=False).site is None
    occupied = Site("o", "Busy pad", LAT0 + 10 * D, LON0, "primary", availability="occupied")
    assert nearest_feasible(LAT0, LON0, [occupied, sites()[0]], z, None, 8).site.id == "s1"
    assert usable_range_m(30, 15, 25, 8) == pytest.approx(0.15 * 25 * 60 * 8)
    assert usable_range_m(None, 15, 25, 8) is None


def test_nearest_site_under_100ms_with_1000_sites():
    z = zoneset()
    many = [Site(f"s{i}", f"S{i}", LAT0 + ((i * 37) % 900 - 450) * D, LON0 + ((i * 53) % 900 - 450) * D / 0.92, "primary") for i in range(1000)]
    worst = 0.0
    for k in range(20):
        c = nearest_feasible(LAT0 + k * D, LON0, many, z, 5000, 8)
        worst = max(worst, c.elapsed_ms)
    assert c.site is not None and worst < 100


def test_nearest_site_worst_case_drone_inside_nfz_is_fast_and_unchanged():
    """Inside a no-fly zone every path crosses it, so every one of 1000 sites needs the
    full geometry check (was ~120 ms). The vectorised checks must give the same
    reasons as the scalar ones and stay under the 100 ms target."""
    z = zoneset()
    many = [Site(f"s{i}", f"S{i}", LAT0 + ((i * 37) % 900 - 450) * D, LON0 + ((i * 53) % 900 - 450) * D / 0.92, "primary") for i in range(1000)]
    here = (LAT0 - 200 * D, LON0)  # centre of the Helipad NFZ
    c = nearest_feasible(*here, many, z, 5000, 8)
    assert c.site is None and len(c.rejected) == 1000 and c.elapsed_ms < 100
    for s in many:
        ok, why = z.point_allowed(s.lat, s.lon)
        cross = z.path_crosses(*here, s.lat, s.lon)
        assert z.points_allowed([s.lat], [s.lon]) == [None if ok else why]
        assert z.paths_cross(*here, [s.lat], [s.lon]) == [cross]


# ------------------------------------------------------------------ API + persistence


def test_landing_site_crud_and_zone_guard(client, db, organization, operator_user, observer_user):
    add_exclusion(db, organization, LAT0 + 200 * D, LON0, kind="nfz")
    h = auth_headers(client, operator_user.email)
    r = client.post("/safety/landing-sites", headers=h, json={"name": "Pad A", "latitude": LAT0 + 50 * D, "longitude": LON0})
    assert r.status_code == 201 and r.json()["zone_ok"] is True
    sid = r.json()["id"]
    bad = client.post("/safety/landing-sites", headers=h, json={"name": "In NFZ", "latitude": LAT0 + 200 * D, "longitude": LON0})
    assert bad.status_code == 409 and bad.json()["code"] == "SITE_IN_RESTRICTED_ZONE"
    assert client.patch(f"/safety/landing-sites/{sid}", headers=h, json={"availability": "occupied"}).json()["availability"] == "occupied"
    assert client.patch(f"/safety/landing-sites/{sid}", headers=h, json={"availability": "maybe"}).status_code == 422
    ho = auth_headers(client, observer_user.email)
    assert client.post("/safety/landing-sites", headers=ho, json={"name": "x", "latitude": 0, "longitude": 0}).status_code == 403
    assert len(client.get("/safety/landing-sites", headers=ho).json()) == 1
    near = client.get(f"/safety/landing-sites/nearest?lat={LAT0}&lon={LON0}", headers=ho).json()
    assert near["site"] is None and near["rejected"][0]["reason"] == "occupied"
    client.patch(f"/safety/landing-sites/{sid}", headers=h, json={"availability": "available"})
    near = client.get(f"/safety/landing-sites/nearest?lat={LAT0}&lon={LON0}", headers=ho).json()
    assert near["site"]["id"] == sid and near["distance_m"] == pytest.approx(50, abs=1) and near["elapsed_ms"] < 100
    assert client.delete(f"/safety/landing-sites/{sid}", headers=h).status_code == 204
    acts = {a.action for a in db.query(AuditLog).filter(AuditLog.resource_id == sid)}
    assert {"landing_site_created", "landing_site_updated", "landing_site_deleted"} <= acts


def test_sites_are_organization_scoped(client, db, organization, operator_user):
    sid = client.post("/safety/landing-sites", headers=auth_headers(client, operator_user.email),
                      json={"name": "Pad", "latitude": LAT0, "longitude": LON0}).json()["id"]
    other = Organization(name="O", slug=f"o-{uuid.uuid4().hex[:6]}")
    db.add(other)
    db.commit()
    h2 = auth_headers(client, _make_user(db, other, "ADMIN").email)
    assert client.get("/safety/landing-sites", headers=h2).json() == []
    assert client.patch(f"/safety/landing-sites/{sid}", headers=h2, json={"name": "mine"}).status_code == 404
    assert client.get(f"/safety/landing-sites/nearest?lat={LAT0}&lon={LON0}", headers=h2).json()["site"] is None


def test_recovery_policy(client, admin_user, operator_user):
    ha, ho = auth_headers(client, admin_user.email), auth_headers(client, operator_user.email)
    p = client.get("/safety/policy", headers=ho).json()
    assert p["geofence_grace_s"] == 5.0 and p["auto_rth"] == {"simulation": True, "hardware": False}
    assert client.put("/safety/policy", headers=ho, json={"geofence_grace_s": 3}).status_code == 403
    assert client.put("/safety/policy", headers=ha, json={"geofence_grace_s": 3, "low_battery_pct": 25}).json()["geofence_grace_s"] == 3
    assert client.put("/safety/policy", headers=ha, json={"battery_reserve_pct": 30}).json()["code"] == "BAD_POLICY"  # reserve ≥ trigger
    assert client.put("/safety/policy", headers=ha, json={"geofence_action": "shoot"}).status_code == 422


def test_system_actor_cannot_log_in(client, db, organization):
    u = mon.system_user(db, organization.id)
    assert u.active is False and u.role == "OPERATOR" and mon.system_user(db, organization.id).id == u.id
    from app.core.security import create_access_token

    assert client.post("/auth/login", json={"email": u.email, "password": "anything"}).status_code in (401, 422)
    # even a validly signed token for the service account is refused (inactive)
    assert client.get("/auth/me", headers={"Authorization": f"Bearer {create_access_token(str(u.id))}"}).status_code == 401


def test_service_tick_records_events_and_commands(db, organization, monkeypatch):
    """End to end: live telemetry → tick → flight_events + command through the executor."""
    from tests.s78_support import session_factory_for

    add_exclusion(db, organization, LAT0 + 200 * D, LON0, half_m=40, kind="exclusion", alt_max=60)
    drone = make_drone(db, organization, "SIM-TICK")
    now = datetime.now(timezone.utc)
    live = SimpleNamespace(latitude=LAT0 + 200 * D, longitude=LON0, altitude=40.0, battery=80.0, armed=True, flight_mode="AUTO", timestamp=now)
    runtime = SimpleNamespace(telemetry_manager=SimpleNamespace(latest={str(drone.id): live}, received_at={str(drone.id): now}))
    issued = []

    def fake_cmd(c):
        issued.append(c.command)
        return {"state": "accepted"}

    svc = mon.SafetyService(session_factory_for(db), None, lambda: runtime, fake_cmd)
    svc.monitor.s.grace_default_s = 0.0  # respond on the second tick
    t1 = svc.tick()
    assert t1["drones"] == 1 and t1["events"] == 1 and t1["elapsed_ms"] < 1000
    live.timestamp = runtime.telemetry_manager.received_at[str(drone.id)] = datetime.now(timezone.utc)
    svc.tick()
    assert issued == ["RTL"]
    kinds = [e.kind for e in db.query(FlightEvent).filter(FlightEvent.drone_id == drone.id).order_by(FlightEvent.occurred_at)]
    assert kinds == ["geofence_breach", "geofence_response", "safety_command"]
    cmd_ev = db.query(FlightEvent).filter(FlightEvent.drone_id == drone.id, FlightEvent.kind == "safety_command").one()
    assert cmd_ev.response_status == "rtl_accepted" and cmd_ev.source == "simulation"
    # stale telemetry: nothing new is commanded
    runtime.telemetry_manager.received_at[str(drone.id)] = datetime.now(timezone.utc) - timedelta(seconds=30)
    live.timestamp = datetime.now(timezone.utc) - timedelta(seconds=30)
    svc.tick()
    assert issued == ["RTL"]


def test_command_refusal_is_recorded(db, organization):
    from tests.s78_support import session_factory_for

    add_exclusion(db, organization, LAT0 + 200 * D, LON0, half_m=40, alt_max=60)
    drone = make_drone(db, organization, "SIM-REF")
    now = datetime.now(timezone.utc)
    live = SimpleNamespace(latitude=LAT0 + 200 * D, longitude=LON0, altitude=40.0, battery=80.0, armed=True, flight_mode="AUTO", timestamp=now)
    runtime = SimpleNamespace(telemetry_manager=SimpleNamespace(latest={str(drone.id): live}, received_at={str(drone.id): now}))

    class Refused(Exception):
        message = "Pilot/autopilot override on SIM-REF"

    def refuse(_c):
        raise Refused()

    svc = mon.SafetyService(session_factory_for(db), None, lambda: runtime, refuse)
    svc.monitor.s.grace_default_s = 0.0
    svc.tick()
    runtime.telemetry_manager.received_at[str(drone.id)] = datetime.now(timezone.utc)
    svc.tick()
    ev = db.query(FlightEvent).filter(FlightEvent.drone_id == drone.id, FlightEvent.kind == "safety_command").one()
    assert ev.response_status == "rtl_refused" and "override" in ev.message and ev.severity == "critical"


def test_monitor_status_endpoint_is_org_scoped(client, admin_user):
    r = client.get("/safety/monitor", headers=auth_headers(client, admin_user.email)).json()
    assert "running" in r


__all__ = ["User"]


def test_geofence_changes_reach_the_monitor_immediately(client, operator_user):
    """A new/changed/deleted zone must be enforced on the next 1 Hz tick, not after the monitor's context cache expires."""
    from app.main import app

    calls: list[int] = []
    prev = getattr(app.state, "safety", None)
    app.state.safety = SimpleNamespace(invalidate=lambda: calls.append(1))
    try:
        h = auth_headers(client, operator_user.email)
        r = client.post("/geofences", headers=h, json={"name": "Pop-up restriction", "type": "exclusion",
                                                       "geometry": square(LAT0, LON0, 30), "altitude_min": 0, "altitude_max": 120})
        assert r.status_code == 201 and len(calls) == 1
        gid = r.json()["id"]
        assert client.patch(f"/geofences/{gid}", headers=h, json={"active": False}).status_code == 200 and len(calls) == 2
        assert client.delete(f"/geofences/{gid}", headers=h).status_code == 204 and len(calls) == 3
    finally:
        app.state.safety = prev
