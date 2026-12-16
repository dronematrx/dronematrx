"""Sprint 10.2 stress finding: stopping a session while its PX4 fleet is still starting
used to be treated as a start-up hang and *retried*, launching a fresh fleet after the
operator's stop. A stop during start-up must end the start, never retry it, and leave
no PX4 process behind."""
import pytest

import simhost.session as session_mod
from simhost.session import SessionError, SessionSpec, SimSession, DroneSpec


class FakeManager:
    px4_build = "/opt/px4"

    def __init__(self):
        self.started: list[int] = []
        self.running: set[int] = set()
        self.on_start = None

    def allocate_indices(self, session_id, n):
        return list(range(n))

    def start(self, session_id, idx, uin, pose, world, workdir, model, extra_env, etc_dir):
        self.started.append(idx)
        self.running.add(idx)
        if self.on_start:
            self.on_start(idx)

        class Inst:
            api_port = 14540 + idx
            gz_model_name = f"m{idx}"
        return Inst()

    def stop_session(self, session_id):
        n = len(self.running)
        self.running.clear()
        return n

    def forget_session(self, session_id):
        pass

    def mark_running(self, session_id, idx):
        pass


class FakeLink:
    def __init__(self, *a, **k):
        self.closed = False
        self.publish_enabled = True

    def open(self):
        pass

    def close(self):
        self.closed = True

    def ready(self):
        return False

    def wait_ready(self, timeout_s):
        if self.closed:
            raise RuntimeError("link closed")


@pytest.fixture()
def sess(monkeypatch, tmp_path):
    monkeypatch.setattr(session_mod, "DroneLink", FakeLink)
    monkeypatch.setattr(session_mod, "patched_etc", lambda build: "/tmp/etc")
    monkeypatch.setattr(session_mod.time, "sleep", lambda s: None)
    drones = [DroneSpec(uin=f"SIH-{i}", drone_id=f"d{i}", name=f"D{i}", pose=f"{i * 6},0,0.2,0,0,0") for i in range(3)]
    spec = SessionSpec(session_id="s", world_sdf=str(tmp_path / "w.sdf"), world_name="w",
                       origin={"latitude": 23.0, "longitude": 72.0}, drones=drones, physics="sih")
    mgr = FakeManager()
    s = SimSession(spec, mgr, tmp_path / "run", publish=lambda *a: None)
    return s, mgr


def test_stop_during_startup_is_not_retried_and_leaves_nothing_running(sess):
    s, mgr = sess
    mgr.on_start = lambda idx: s.stop() if idx == 1 else None  # operator stops while drone 2 starts
    with pytest.raises(SessionError, match="stopped during start-up"):
        s.start()
    assert s.startup_attempts == 1  # no retry
    assert mgr.started == [0, 1]    # drone 3 never launched
    assert mgr.running == set()     # everything launched was stopped
    assert s.state == "stopped"


def test_startup_hang_without_stop_is_still_retried_once(sess, monkeypatch):
    s, mgr = sess

    def hang(self, timeout_s):
        raise RuntimeError("no heartbeat")
    monkeypatch.setattr(FakeLink, "wait_ready", hang)
    with pytest.raises(SessionError):
        s.start()
    assert s.startup_attempts == 2  # the existing one-retry behaviour is kept
