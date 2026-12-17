"""Helpers for the public API tests (Sprint 11)."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

from app.models import Organization
from app.models.mission import Mission
from app.models.simulation import SimulationSession
from app.services import api_keys
from app.services.mission_state_service import MissionStateService
from tests.conftest import _make_user

V1 = "/api/v1"


def make_key(db, user, role: str = "OBSERVER", days: int | None = 90, rate: int | None = None):
    """(ApiKey, headers). Created through the service the endpoint uses."""
    k, raw = api_keys.create(db, user, f"{role.lower()} key", role, days, rate, None)
    return k, {"X-API-Key": raw}


def other_org_admin(db):
    org = Organization(name="Other Org", slug=f"other-{uuid.uuid4().hex[:8]}")
    db.add(org)
    db.commit()
    db.refresh(org)
    return org, _make_user(db, org, "ADMIN")


def update(drone, **kw):
    """What a telemetry provider hands to the manager."""
    base = dict(drone_id=drone.id, name=drone.name, latitude=23.2156, longitude=72.6369, altitude=40.0, speed=5.0, heading=90.0, battery=80.0,
                flight_mode="MISSION", armed=True, gps_status="3D_FIX", status="active", link_type="wifi", link_quality=95,
                timestamp=datetime.now(timezone.utc))
    return SimpleNamespace(**{**base, **kw})


class FakeOrchestrator:
    """Stands in for the simulation runner: performs the same state changes, in the
    caller's transaction, without a simulator. The real one runs in scripts/verify_public_api.py."""

    def __init__(self, db, user):
        self.db, self.user, self.calls, self.runs = db, user, [], {}

    def _set(self, sid, state):
        s = self.db.get(SimulationSession, sid)
        s.state = state
        self.db.commit()
        return self.db.get(Mission, s.mission_id)

    async def launch(self, sid, user_id):
        self.calls.append("launch")
        m = self._set(sid, "running")
        states = MissionStateService(self.db)
        if m.status == "validating":
            states.transition(m, "armed", self.user, "sim")
        states.transition(m, "active", self.user, "sim")

    async def pause(self, sid, paused):
        self.calls.append("pause" if paused else "resume")
        self._set(sid, "paused" if paused else "running")

    async def finish(self, sid, state, reason, user_id):
        self.calls.append(f"finish:{state}")
        m = self._set(sid, "aborted")
        MissionStateService(self.db).transition(m, "aborted", self.user, reason)

    def broadcast_soon(self, payload, organization_id=None):
        pass

    def telemetry_ready(self) -> bool:
        return True
