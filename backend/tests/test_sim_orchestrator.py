"""Sprint 5: orchestrator behaviour on simulator events.

The orchestrator is real; the simulator side is FakeSimhost plus
simhost-shaped NATS messages fed through `on_bus_message` -- the same hook
the FleetRuntime `ui` consumer calls in production. Real Gazebo/PX4 runs are
in test_sim_gazebo_integration.py."""
import asyncio
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone

import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.models import Drone, Mission
from app.models.simulation import SimulationEvent, SimulationReport, SimulationSession
from app.services.simulation import orchestrator as orch_mod
from app.services.simulation.orchestrator import SimulationOrchestrator
from tests.planning_support import headers_for
from tests.sim_support import FakeSimhost, plan_sim_mission


@dataclass
class Msg:
    uin: str
    kind: str
    payload: dict


class FakeConnections:
    def __init__(self):
        self.sent: list[dict] = []

    async def broadcast_json(self, payload, organization_id=None):
        self.sent.append(payload)


@dataclass
class FakeRuntime:
    nats_ok: bool = True
    message_listeners: list = field(default_factory=list)


@pytest.fixture()
def env(client, admin_user, db, monkeypatch, tmp_path):
    fake = FakeSimhost()
    monkeypatch.setattr(orch_mod, "SimhostClient", lambda *a, **k: fake)
    monkeypatch.setattr(orch_mod.settings, "SIM_WORKSPACE_DIR", str(tmp_path / "ws"))
    h = headers_for(client, admin_user)

    def make(drones=2, template="survey", flight=None, session=None):
        # Small fleets may not cover every lane on one battery: accept that at
        # validation (the report then shows the unassigned tasks).
        mid = plan_sim_mission(client, h, drones=drones, template=template, flight=flight, constraints={"accept_unassigned": True})
        sid = client.post("/simulations", headers=h, json={"mission_id": mid, "dem_source": "flat", **(session or {})}).json()["id"]
        assert client.post(f"/simulations/{sid}/world/generate", headers=h).status_code == 200
        sess = db.get(SimulationSession, uuid.UUID(sid))
        sess.progress = {"preflight": {"passed": True, "checks": []}}
        # Telemetry from the spawned SITL fleet (as the FleetRuntime would persist it).
        for inst in sess.instances:
            d = db.get(Drone, inst.drone_id)
            d.status, d.gps_status, d.last_telemetry_at = "online", "3D_FIX", datetime.now(timezone.utc)
        db.commit()
        orch = SimulationOrchestrator(sessionmaker(bind=db.get_bind()), FakeConnections(), FakeRuntime(), client=fake)
        return orch, uuid.UUID(sid), uuid.UUID(mid)

    return make, fake, admin_user, db


def tel(run, uin, **kw):
    dr = run.drones[uin]
    base = {"session_id": str(run.session_id), "sim_time_s": run.sim_time_s + 1.0, "latitude": dr.start[1], "longitude": dr.start[0],
            "altitude": 40.0, "battery": 90.0, "flight_mode": "MISSION", "armed": True, "landed_state": 2, "reached_max": -1,
            "mission_current": 2, "truth_lat": dr.start[1], "truth_lon": dr.start[0], "truth_z": 40.0}
    return Msg(uin, "telemetry", {**base, **kw})


def exit_seqs(dr):
    return sorted(s for s, v in dr.seq_map.items() if v.get("role") == "exit")


async def _drain(orch, sid, timeout=10.0):
    t0 = time.time()
    while sid in orch.runs and time.time() - t0 < timeout:
        await asyncio.sleep(0.05)
    for _ in range(20):
        await asyncio.sleep(0.01)


def events(db, sid):
    db.expire_all()
    return [e for e in db.execute(select(SimulationEvent).where(SimulationEvent.session_id == sid).order_by(SimulationEvent.created_at)).scalars()]


def test_pause_refused_by_the_simulator_is_a_clear_error(env):
    """PX4 SIH physics has no pause; this used to surface as an internal server error."""
    from app.services.simulation.orchestrator import SimulationError
    from app.services.simulation.simhost import SimhostError
    make, fake, user, db = env
    orch, sid, _ = make(drones=2)

    def refuse(_sid, status=[409, None]):
        raise SimhostError("PX4 SIH cannot be paused", status.pop(0))
    fake.pause = refuse

    async def go():
        orch._loop = asyncio.get_running_loop()
        await asyncio.to_thread(orch._launch_sync, sid, user.id)
        for code, status in (("PAUSE_NOT_SUPPORTED", 409), ("SIMHOST_UNAVAILABLE", 503)):
            with pytest.raises(SimulationError) as e:
                await orch.pause(sid, True)
            assert (e.value.code, e.value.status) == (code, status)
        assert orch.runs[sid].state == "running" and not orch.runs[sid].paused

    asyncio.run(go())


def test_launch_uploads_cbba_routes_and_activates_mission(env):
    make, fake, user, db = env
    orch, sid, mid = make(drones=2)

    async def go():
        orch._loop = asyncio.get_running_loop()
        await asyncio.to_thread(orch._launch_sync, sid, user.id)

    asyncio.run(go())
    db.expire_all()
    assert db.get(Mission, mid).status == "active"
    sess = db.get(SimulationSession, sid)
    assert sess.state == "running" and sess.spawned_drones == sess.requested_drones == 2
    create = next(c for c in fake.calls if c[0] == "create_session")[1]
    assert [d["uin"] for d in create["drones"]] == [i.uin for i in sess.instances]
    assert all(d["pose"].count(",") == 5 for d in create["drones"])
    uploads = [c for c in fake.calls if c[0] == "upload"]
    assert uploads and all(len(items) > 3 for u in uploads for items in u[2].values())
    starts = [c for c in fake.calls if c[0] == "command" and c[2] == "mission_start"]
    assert len(starts) == sum(1 for i in sess.instances if i.bundle)
    assert {e.event_type for e in events(db, sid)} >= {"sitl_ready", "mission_uploaded", "running"}


def test_altitude_layers_spread_cruise_altitudes(env, client):
    """Sprint 10.2: ORCA does not steer PX4-flown drones, so a session can spread the
    fleet over cruise altitudes 10 m apart (drone i at base + (i % layers) * 10 m)."""
    make, fake, user, db = env
    orch, sid, mid = make(drones=3, session={"altitude_layers": 3})
    assert db.get(SimulationSession, sid).config["altitude_layers"] == 3

    async def go():
        orch._loop = asyncio.get_running_loop()
        await asyncio.to_thread(orch._launch_sync, sid, user.id)

    asyncio.run(go())
    run = orch.runs[sid]
    first = next(c for c in fake.calls if c[0] == "upload")[2]
    cruise = {}
    for uin, items in first.items():
        alts = {round(i["alt"], 1) for i in items if i["command"] in (16, 22)}  # NAV_WAYPOINT, NAV_TAKEOFF
        assert len(alts) == 1, alts
        cruise[run.drones[uin].index] = alts.pop()
    base = min(cruise.values())
    assert cruise == {i: base + (i % 3) * orch_mod.ALT_LAYER_SPACING_M for i in cruise}
    assert len(set(cruise.values())) == len(cruise)


def test_altitude_layers_limits(env, client):
    make, fake, user, db = env
    h = headers_for(client, user)
    mid = plan_sim_mission(client, h, drones=2, constraints={"accept_unassigned": True})
    r = client.post("/simulations", headers=h, json={"mission_id": mid, "dem_source": "flat", "altitude_layers": 9})
    assert r.status_code == 422
    r = client.post("/simulations", headers=h, json={"mission_id": mid, "dem_source": "flat", "altitude_layers": 8})
    assert r.status_code in (200, 201), r.text  # 40 m + 7 * 10 m = 110 m <= 120 m
    assert orch_mod.layer_altitude(40.0, 5, 1) == 40.0 and orch_mod.layer_altitude(40.0, 5, 4) == 50.0


def test_task_completion_crash_reallocation_and_report(env):
    make, fake, user, db = env
    orch, sid, mid = make(drones=2)

    async def go():
        orch._loop = asyncio.get_running_loop()
        await asyncio.to_thread(orch._launch_sync, sid, user.id)
        run = orch.runs[sid]
        a, b = sorted(run.drones)
        for u in (a, b):
            await orch.on_bus_message(tel(run, u))
        # Planned != completed: nothing is completed until PX4 reports it.
        assert orch.progress(run)["tasks_completed"] == 0
        first_exit = exit_seqs(run.drones[a])[0]
        await orch.on_bus_message(tel(run, a, reached_max=first_exit))
        assert orch.progress(run)["tasks_completed"] == 1
        b_tasks = [k for k, _ in run.drones[b].path]
        assert b_tasks
        fake.calls.clear()
        # SITL crash of drone b.
        await orch.on_bus_message(Msg(b, "alert", {"type": "sim", "kind": "process_exited", "session_id": str(sid), "returncode": -9, "expected": False}))
        assert run.drones[b].failed
        # the CBBA decision is immediate; the uploads run in the background (they
        # must not block the telemetry handler)
        assert await orch.replans_settled(sid)
        # b's unfinished tasks were re-allocated by CBBA: each either moved to a
        # or (battery/endurance infeasible for a) is now a failed task.
        a_tasks = {k for k, _ in run.drones[a].path}
        for k in b_tasks:
            assert k in a_tasks or run.tasks[k]["status"] == "failed", k
        assert any(k in a_tasks for k in b_tasks)
        assert any(c[0] == "upload" and a in c[2] for c in fake.calls)
        assert [c[2] for c in fake.calls if c[0] == "command" and c[1] == a][:1] == ["hold"]
        # a completes everything and lands.
        last = exit_seqs(run.drones[a])[-1]
        await orch.on_bus_message(tel(run, a, reached_max=last))
        await orch.on_bus_message(tel(run, a, reached_max=last, armed=False, landed_state=1, battery=61.0, flight_mode="RTL"))
        await _drain(orch, sid)

    asyncio.run(go())
    db.expire_all()
    sess = db.get(SimulationSession, sid)
    assert sess.state == "completed"
    assert db.get(Mission, mid).status == "completed"
    types = [e.event_type for e in events(db, sid)]
    for t in ("task_completed", "process_crashed", "drone_unavailable", "tasks_reallocated", "drone_mission_complete", "mission_completed", "report_generated"):
        assert t in types, (t, types)
    realloc = next(e for e in events(db, sid) if e.event_type == "tasks_reallocated")
    assert realloc.mission_outcome == "replanned" and realloc.details["moved"]
    report = db.execute(select(SimulationReport).where(SimulationReport.session_id == sid)).scalar_one()
    d = report.data
    ts = d["task_summary"]
    assert ts["completed"] + ts["failed"] == ts["assigned"] and ts["completed"] > ts["failed"]
    assert ts["failed"] == len(realloc.details["unassigned"])
    assert d["failure_summary"]["drone_failures"] == 1 and d["failure_summary"]["reallocation_events"] == 1
    assert d["mission_summary"]["drones_requested"] == d["mission_summary"]["drones_spawned"] == 2
    assert report.generation_ms < 30_000
    assert any(c[0] == "stop" for c in fake.calls), "simulator processes must be cleaned up"


def test_all_drones_failed_aborts(env):
    make, fake, user, db = env
    orch, sid, mid = make(drones=1)

    async def go():
        orch._loop = asyncio.get_running_loop()
        await asyncio.to_thread(orch._launch_sync, sid, user.id)
        run = orch.runs[sid]
        (a,) = run.drones
        await orch.on_bus_message(tel(run, a))
        await orch.on_bus_message(Msg(a, "alert", {"kind": "process_exited", "session_id": str(sid), "returncode": -9, "expected": False}))
        await _drain(orch, sid)

    asyncio.run(go())
    db.expire_all()
    assert db.get(SimulationSession, sid).state == "aborted"
    assert db.get(Mission, mid).status == "aborted"
    report = db.execute(select(SimulationReport).where(SimulationReport.session_id == sid)).scalar_one()
    assert report.data["task_summary"]["failed"] > 0


def test_low_battery_commands_rtl_and_reallocates(env):
    make, fake, user, db = env
    orch, sid, mid = make(drones=2)

    async def go():
        orch._loop = asyncio.get_running_loop()
        await asyncio.to_thread(orch._launch_sync, sid, user.id)
        run = orch.runs[sid]
        a, b = sorted(run.drones)
        for u in (a, b):
            await orch.on_bus_message(tel(run, u))
        fake.calls.clear()
        await orch.on_bus_message(tel(run, b, battery=20.0))  # reserve is 25 %
        assert ("command", b, "rtl", {}) in fake.calls
        assert run.drones[b].returning and not run.drones[b].path

    asyncio.run(go())
    types = [e.event_type for e in events(db, sid)]
    assert "battery_low" in types and "tasks_reallocated" in types


def test_comm_loss_and_restore(env, monkeypatch):
    make, fake, user, db = env
    orch, sid, mid = make(drones=1)
    monkeypatch.setattr(orch_mod.settings, "SIM_COMM_LOSS_S", 0.2)

    async def go():
        orch._loop = asyncio.get_running_loop()
        await asyncio.to_thread(orch._launch_sync, sid, user.id)
        run = orch.runs[sid]
        (a,) = run.drones
        await orch.on_bus_message(tel(run, a))
        await asyncio.sleep(0.3)
        await orch._tick(run)
        assert run.drones[a].comm_lost
        await orch.on_bus_message(tel(run, a))
        assert not run.drones[a].comm_lost

    asyncio.run(go())
    types = [e.event_type for e in events(db, sid)]
    assert types.index("comm_lost") < types.index("comm_restored")


def test_failure_controls_and_collision(env):
    make, fake, user, db = env
    orch, sid, mid = make(drones=1)

    async def go():
        orch._loop = asyncio.get_running_loop()
        await asyncio.to_thread(orch._launch_sync, sid, user.id)
        run = orch.runs[sid]
        (a,) = run.drones
        dr = run.drones[a]
        await orch.on_bus_message(tel(run, a))
        await orch.pause(sid, True)
        await orch.pause(sid, False)
        await orch.set_speed(sid, 5.0)
        await orch.inject_failure(sid, "link", dr.drone_id, {"latency_ms": 400, "loss_pct": 30})
        await orch.inject_failure(sid, "gps_drift", dr.drone_id, {"enabled": True})
        await orch.inject_failure(sid, "obstacle", None, {"latitude": dr.start[1], "longitude": dr.start[0]})
        # Gazebo truth inside the obstacle footprint, below its top -> collision event.
        await orch.on_bus_message(tel(run, a, truth_z=10.0))
        assert run.drones[a].collided_with
        with pytest.raises(orch_mod.SimulationError):
            await orch.set_speed(sid, 3.0)

    asyncio.run(go())
    assert [c for c in fake.calls if c[0] in ("pause", "resume", "speed")] == [("pause",), ("resume",), ("speed", 5.0)]
    types = [e.event_type for e in events(db, sid)]
    for t in ("paused", "resumed", "speed_changed", "failure_injected", "comm_degraded", "gps_drift", "obstacle_spawned", "collision"):
        assert t in types, t


def test_report_comparison_flags_incompatible(env, client):
    make, fake, user, db = env
    h = headers_for(client, user)
    reports = []
    for drones, outcome in ((2, "stopped"), (1, "aborted")):
        orch, sid, mid = make(drones=drones)

        async def go(orch=orch, sid=sid, outcome=outcome):
            orch._loop = asyncio.get_running_loop()
            await asyncio.to_thread(orch._launch_sync, sid, user.id)
            await orch.finish(sid, outcome, "test")

        asyncio.run(go())
        reports.append(sid)
    r = client.post(f"/simulations/{reports[0]}/report/compare", headers=h, json={"baseline_session_id": str(reports[1])})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["compatible"] is False and any("fleet size" in w for w in body["warnings"])
    assert any("Different outcome (stopped vs aborted)" in w for w in body["warnings"])
    assert set(body["diff"]) >= {"coverage_pct", "battery_used_total_pct", "simulated_duration_s", "tasks_completed", "tasks_failed", "drone_failures"}


def test_stale_progress_from_previous_mission_is_ignored(env):
    """After a re-plan upload, frames still carrying the old mission's
    progress must not complete tasks of the new mission."""
    make, fake, user, db = env
    orch, sid, mid = make(drones=2)

    async def go():
        orch._loop = asyncio.get_running_loop()
        await asyncio.to_thread(orch._launch_sync, sid, user.id)
        run = orch.runs[sid]
        a, b = sorted(run.drones)
        for u in (a, b):
            await orch.on_bus_message(tel(run, u, mission_gen=1))
        await orch.on_bus_message(Msg(b, "alert", {"kind": "process_exited", "session_id": str(sid), "returncode": -9, "expected": False}))
        assert run.drones[a].mission_gen is None  # replacement upload in flight: progress ignored
        assert await orch.replans_settled(sid)
        assert run.drones[a].mission_gen == 2
        before = orch.progress(run)["tasks_completed"]
        # Old-mission frame with a high reached index: must be ignored.
        await orch.on_bus_message(tel(run, a, mission_gen=1, reached_max=40))
        await orch.on_bus_message(Msg(a, "alert", {"kind": "waypoint_reached", "seq": 40, "mission_gen": 1, "session_id": str(sid)}))
        assert orch.progress(run)["tasks_completed"] == before
        # The current mission's progress is applied.
        first_exit = exit_seqs(run.drones[a])[0]
        await orch.on_bus_message(tel(run, a, mission_gen=2, reached_max=first_exit))
        assert orch.progress(run)["tasks_completed"] == before + 1

    asyncio.run(go())


def test_replan_uploads_do_not_block_telemetry(env, monkeypatch):
    """Sprint 10.2: a re-allocation used to await every drone's HOLD -> upload -> MISSION
    inside the bus handler, so telemetry of the whole fleet queued behind it and every
    drone was marked comm_lost. The handler must now return while uploads are running."""
    import threading

    make, fake, user, db = env
    orch, sid, mid = make(drones=3)
    gate = threading.Event()
    real_upload = fake.upload_missions

    def slow_upload(session_id, missions, start=False):
        gate.wait(10)  # simhost busy with a slow MAVLink mission upload
        return real_upload(session_id, missions, start)

    async def go():
        orch._loop = asyncio.get_running_loop()
        await asyncio.to_thread(orch._launch_sync, sid, user.id)
        run = orch.runs[sid]
        a, b, c = sorted(run.drones)
        for u in (a, b, c):
            await orch.on_bus_message(tel(run, u))
        monkeypatch.setattr(fake, "upload_missions", slow_upload)
        t0 = time.monotonic()
        await orch.on_bus_message(Msg(c, "alert", {"kind": "process_exited", "session_id": str(sid), "returncode": -9, "expected": False}))
        handler_s = time.monotonic() - t0
        assert run.pending_replans == 1  # uploads still blocked
        # telemetry keeps flowing meanwhile
        await orch.on_bus_message(tel(run, a, battery=88.0))
        assert run.drones[a].battery == 88.0
        gate.set()
        assert await orch.replans_settled(sid)
        return handler_s

    handler_s = asyncio.run(go())
    assert handler_s < 5.0, handler_s
    assert "mission_uploaded" in [e.event_type for e in events(db, sid)]


def _crash(sid, uin):
    return Msg(uin, "alert", {"kind": "process_exited", "session_id": str(sid), "returncode": -9, "expected": False})


def test_replan_upload_is_retried(env, monkeypatch):
    """One MAVLink timeout during a re-plan upload is retried, not fatal."""
    from app.services.simulation.simhost import SimhostError

    make, fake, user, db = env
    monkeypatch.setattr(orch_mod, "REPLAN_RETRY_S", 0.0)
    orch, sid, mid = make(drones=3)
    real = fake.upload_missions
    failed = []

    def flaky(session_id, missions, start=False):
        if not failed:
            failed.append(list(missions))
            raise SimhostError("Mission upload timed out")
        return real(session_id, missions, start)

    async def go():
        orch._loop = asyncio.get_running_loop()
        await asyncio.to_thread(orch._launch_sync, sid, user.id)
        run = orch.runs[sid]
        a, b, c = sorted(run.drones)
        for u in (a, b, c):
            await orch.on_bus_message(tel(run, u))
        monkeypatch.setattr(fake, "upload_missions", flaky)
        await orch.on_bus_message(_crash(sid, c))
        assert await orch.replans_settled(sid)
        return run, (a, b)

    run, survivors = asyncio.run(go())
    assert failed  # the first attempt really failed
    assert not any(run.drones[u].returning for u in survivors)
    up = [e for e in events(db, sid) if e.event_type == "mission_uploaded" and "Re-planned" in (e.response or "")]
    assert up and up[-1].mission_outcome == "replanned", [e.response for e in up]


def test_replan_upload_failure_sends_drone_home_and_reallocates(env, monkeypatch):
    """A drone whose new route never gets on board must not hover in HOLD forever
    (seen in the 16-drone stress run): after the retries it returns to launch and its
    tasks go to the remaining drones."""
    from app.services.simulation.simhost import SimhostError

    make, fake, user, db = env
    monkeypatch.setattr(orch_mod, "REPLAN_RETRY_S", 0.0)
    monkeypatch.setattr(orch_mod, "REPLAN_COOLDOWN_S", 0.0)
    orch, sid, mid = make(drones=3)
    real = fake.upload_missions
    attempts = []

    async def go():
        orch._loop = asyncio.get_running_loop()
        await asyncio.to_thread(orch._launch_sync, sid, user.id)
        run = orch.runs[sid]
        a, b, c = sorted(run.drones)
        for u in (a, b, c):
            await orch.on_bus_message(tel(run, u))

        def broken_for_b(session_id, missions, start=False):
            if b in missions:
                attempts.append(b)
                raise SimhostError("No COMMAND_ACK for command 176")
            return real(session_id, missions, start)

        monkeypatch.setattr(fake, "upload_missions", broken_for_b)
        await orch.on_bus_message(_crash(sid, c))
        assert await orch.replans_settled(sid)
        return run, a, b

    run, a, b = asyncio.run(go())
    if not attempts:
        pytest.skip("CBBA left drone b's route unchanged in this plan")
    assert len(attempts) == orch_mod.REPLAN_ATTEMPTS * orch_mod.REPLAN_ROUNDS
    assert run.drones[b].returning and run.drones[b].path == []
    assert ("command", b, "rtl", {}) in fake.calls or any(c[0] == "command" and c[1] == b and c[2] in ("rtl", "return_to_launch") for c in fake.calls)
    evs = events(db, sid)
    rth = [e for e in evs if e.event_type == "rth_commanded"]
    assert rth and rth[0].details["reason"] == "replan_upload_failed"
    realloc = [e for e in evs if e.event_type == "tasks_reallocated" and e.details.get("reason") == "replan_upload_failed"]
    assert realloc
    # nothing is left assigned to b
    assert all(t["drone"] != b or t["status"] in ("completed", "failed") for t in run.tasks.values())


def test_congested_replan_recovers_without_sending_drones_home(env, monkeypatch):
    """Stress run 3: every upload of a large re-plan failed while the links were congested
    and each failure sent another drone home. A cool-down round must recover them."""
    from app.services.simulation.simhost import SimhostError

    make, fake, user, db = env
    monkeypatch.setattr(orch_mod, "REPLAN_RETRY_S", 0.0)
    monkeypatch.setattr(orch_mod, "REPLAN_COOLDOWN_S", 0.0)
    orch, sid, mid = make(drones=4)
    real = fake.upload_missions
    seen = []

    def congested(session_id, missions, start=False):
        seen.append(list(missions))
        if len(seen) <= orch_mod.REPLAN_ATTEMPTS * 3:  # the whole first round fails
            raise SimhostError("No COMMAND_ACK for command 176")
        return real(session_id, missions, start)

    async def go():
        orch._loop = asyncio.get_running_loop()
        await asyncio.to_thread(orch._launch_sync, sid, user.id)
        run = orch.runs[sid]
        uins = sorted(run.drones)
        for u in uins:
            await orch.on_bus_message(tel(run, u))
        monkeypatch.setattr(fake, "upload_missions", congested)
        await orch.on_bus_message(_crash(sid, uins[-1]))
        assert await orch.replans_settled(sid)
        return run, uins[:-1]

    run, survivors = asyncio.run(go())
    assert seen
    assert not any(run.drones[u].returning for u in survivors)
    assert not [e for e in events(db, sid) if e.event_type == "rth_commanded"]


def test_replan_upload_concurrency_is_bounded(env, monkeypatch):
    import threading
    import time as _t

    make, fake, user, db = env
    orch, sid, mid = make(drones=8)
    real = fake.upload_missions
    lock = threading.Lock()
    live = [0]
    peak = [0]

    def slow(session_id, missions, start=False):
        with lock:
            live[0] += 1
            peak[0] = max(peak[0], live[0])
        _t.sleep(0.05)
        with lock:
            live[0] -= 1
        return real(session_id, missions, start)

    async def go():
        orch._loop = asyncio.get_running_loop()
        await asyncio.to_thread(orch._launch_sync, sid, user.id)
        run = orch.runs[sid]
        uins = sorted(run.drones)
        for u in uins:
            await orch.on_bus_message(tel(run, u))
        monkeypatch.setattr(fake, "upload_missions", slow)
        await orch.on_bus_message(_crash(sid, uins[-1]))
        assert await orch.replans_settled(sid)

    asyncio.run(go())
    assert peak[0] <= orch_mod.REPLAN_CONCURRENCY


def test_resume_after_pause_is_not_a_comm_loss(env, monkeypatch):
    make, fake, user, db = env
    orch, sid, mid = make(drones=1)
    monkeypatch.setattr(orch_mod.settings, "SIM_COMM_LOSS_S", 0.3)

    async def go():
        orch._loop = asyncio.get_running_loop()
        await asyncio.to_thread(orch._launch_sync, sid, user.id)
        run = orch.runs[sid]
        (a,) = run.drones
        await orch.on_bus_message(tel(run, a))
        await orch.pause(sid, True)
        await asyncio.sleep(0.5)  # paused: no telemetry, no comm-loss checks
        await orch._tick(run)
        await orch.pause(sid, False)
        await orch._tick(run)  # immediately after resume
        assert not run.drones[a].comm_lost

    asyncio.run(go())
    assert "comm_lost" not in [e.event_type for e in events(db, sid)]


def test_simulator_failure_ends_the_run(env, monkeypatch):
    """Gazebo server death is reported by simhost as a failed session: the run
    ends as failed with the simulator's error, instead of waiting forever."""
    make, fake, user, db = env
    orch, sid, mid = make(drones=1)
    error = "Gazebo server exited (code -6); see /workspace/x/run/gz_server.log"

    async def go():
        orch._loop = asyncio.get_running_loop()
        await asyncio.to_thread(orch._launch_sync, sid, user.id)
        run = orch.runs[sid]
        monkeypatch.setattr(fake, "status", lambda session_id: {"state": "failed", "error": error, "stats": {"sim_time_s": 12.0}, "guardrail": {}})
        await orch._tick(run)
        await orch._tick(run)  # a second tick must not record it twice
        await _drain(orch, sid)

    asyncio.run(go())
    db.expire_all()
    assert db.get(SimulationSession, sid).state == "failed"
    assert db.get(Mission, mid).status == "aborted"
    failed = [e for e in events(db, sid) if e.event_type == "simulator_failed"]
    assert len(failed) == 1 and failed[0].response == error


def test_seeded_simulated_drones_do_not_displace_the_sim_fleet(db, admin_user):
    """Stress runs: seeded "E2E-SIM-01" drones sort before "SIM-01" and took two of the
    16 slots. The provisioned SIM-NN fleet must come first."""
    from app.models import Organization
    from app.services.simulation.fleet import SIM_FLEET_SIZE, ensure_sim_fleet

    org = db.get(Organization, admin_user.organization_id)
    db.add(Drone(organization_id=org.id, name="E2E-SIM-01", uin=f"E2E-{uuid.uuid4().hex[:6]}", vehicle_type="quadrotor",
                 model="x500", firmware="PX4", status="offline", battery=100.0, simulated=True))
    db.commit()
    fleet = ensure_sim_fleet(db, org)
    assert [d.name for d in fleet[:SIM_FLEET_SIZE]] == [f"SIM-{n:02d}" for n in range(1, SIM_FLEET_SIZE + 1)]
    assert fleet[-1].name == "E2E-SIM-01"


def test_unconverged_cbba_keeps_routes_and_hands_out_lost_tasks(env, monkeypatch):
    """Stress run: CBBA hit its time limit under load and its partial result left tasks
    that survivors were already flying unassigned; they were all marked failed."""
    from app.services.coordination import AllocationResult

    make, fake, user, db = env
    orch, sid, mid = make(drones=3)

    def timed_out(run, lost, survivors, remaining):
        return AllocationResult(algorithm="cbba", converged=False, timed_out=True, iterations=5, consensus_rounds=5,
                                messages_exchanged=0, convergence_time_s=5.0, assignments={}, winning_bids={},
                                agent_plans={}, unassigned={k: "timeout" for k in run.tasks})

    async def go():
        orch._loop = asyncio.get_running_loop()
        await asyncio.to_thread(orch._launch_sync, sid, user.id)
        run = orch.runs[sid]
        a, b, c = sorted(run.drones)
        for u in (a, b, c):
            await orch.on_bus_message(tel(run, u))
        before = {u: list(run.drones[u].path) for u in (a, b)}
        lost = [k for k, _ in run.drones[c].path]
        monkeypatch.setattr(orch, "_cbba_reallocate", timed_out)
        await orch.on_bus_message(_crash(sid, c))
        assert await orch.replans_settled(sid)
        return run, (a, b), before, lost

    run, survivors, before, lost = asyncio.run(go())
    assert lost, "drone c had no tasks in this plan"
    assert not [k for k, t in run.tasks.items() if t["status"] == "failed"]
    for u in survivors:  # survivors' routes are kept, as a prefix
        assert run.drones[u].path[:len(before[u])] == before[u]
    assigned = {k for u in survivors for k, _ in run.drones[u].path}
    assert set(lost) <= assigned
    ev = [e for e in events(db, sid) if e.event_type == "tasks_reallocated"][-1]
    assert ev.details["fallback"] is True and ev.details["unassigned"] == []
