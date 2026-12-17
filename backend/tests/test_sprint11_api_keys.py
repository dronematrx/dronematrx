"""Sprint 11: API key lifecycle, authentication, permissions, organization isolation, rate limits."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.core import rate_limit
from app.core.config import get_settings
from app.core.permissions import permissions_for
from app.models import AuditLog
from app.models.sprint11 import ApiKey
from app.services import api_keys
from tests.conftest import auth_headers
from tests.s11_support import V1, make_key, other_org_admin


def err(r, status, code):
    assert r.status_code == status, r.text
    e = r.json()["error"]
    assert set(e) == {"code", "message", "details", "request_id"} and e["code"] == code, e
    assert e["request_id"] == r.headers["X-Request-ID"]
    return e


# ------------------------------------------------------------- lifecycle

def test_key_is_shown_once_and_stored_hashed(client, db, admin_user):
    h = auth_headers(client, admin_user.email)
    r = client.post(f"{V1}/api-keys", headers=h, json={"name": "Weather", "role": "ANALYST", "expires_in_days": 30})
    assert r.status_code == 201, r.text
    d = r.json()["data"]
    raw = d["api_key"]
    assert raw.startswith("dmx_") and len(raw) > 50 and raw.startswith(d["prefix"])
    row = db.get(ApiKey, uuid.UUID(d["id"]))
    assert row.key_hash == api_keys.digest(raw) and raw not in str({c.name: getattr(row, c.name) for c in ApiKey.__table__.columns})
    secret = raw.split("_", 2)[2]
    for path in (f"{V1}/api-keys", f"{V1}/api-keys/{d['id']}"):
        body = client.get(path, headers=h).text
        assert secret not in body and "key_hash" not in body and row.key_hash not in body
    assert 29 <= (datetime.fromisoformat(d["expires_at"].replace("Z", "+00:00")) - datetime.now(timezone.utc)).days <= 30
    # ... and the secret is not in the audit log either
    assert secret not in str([a.event_metadata for a in db.execute(select(AuditLog)).scalars()])


@pytest.mark.parametrize("header", ["X-API-Key", "Authorization"])
def test_key_authenticates_and_usage_is_tracked(client, db, admin_user, header):
    k, h = make_key(db, admin_user, "ANALYST")
    raw = h["X-API-Key"]
    headers = {header: raw if header == "X-API-Key" else f"Bearer {raw}"}
    for _ in range(3):
        r = client.get(f"{V1}/me", headers=headers)
        assert r.status_code == 200, r.text
    d = r.json()["data"]
    assert d["authenticated_with"] == "api_key" and d["role"] == "ANALYST" and d["organization_id"] == str(admin_user.organization_id)
    assert d["permissions"] == permissions_for("ANALYST")
    db.refresh(k)
    assert k.request_count == 3 and k.last_used_at is not None


def test_revoked_key_stops_at_once(client, db, admin_user):
    k, h = make_key(db, admin_user)
    admin = auth_headers(client, admin_user.email)
    assert client.get(f"{V1}/me", headers=h).status_code == 200
    r = client.delete(f"{V1}/api-keys/{k.id}", headers=admin)
    assert r.status_code == 200 and r.json()["data"]["state"] == "revoked"
    err(client.get(f"{V1}/me", headers=h), 401, "API_KEY_REVOKED")
    assert client.delete(f"{V1}/api-keys/{k.id}", headers=admin).status_code == 200  # idempotent
    assert client.get(f"{V1}/api-keys?state=inactive", headers=admin).json()["pagination"]["total"] == 1
    assert client.get(f"{V1}/api-keys?state=active", headers=admin).json()["pagination"]["total"] == 0


def test_expired_key_is_refused(client, db, admin_user):
    k, h = make_key(db, admin_user)
    k.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db.commit()
    err(client.get(f"{V1}/me", headers=h), 401, "API_KEY_EXPIRED")


def test_rotation_without_and_with_overlap(client, db, admin_user):
    admin = auth_headers(client, admin_user.email)
    k, old = make_key(db, admin_user, "OPERATOR", rate=77)
    r = client.post(f"{V1}/api-keys/{k.id}/rotate", headers=admin)
    assert r.status_code == 201, r.text
    d = r.json()["data"]
    assert (d["role"], d["rate_limit_per_min"], d["rotated_from_id"]) == ("OPERATOR", 77, str(k.id))
    err(client.get(f"{V1}/me", headers=old), 401, "API_KEY_REVOKED")
    new = {"X-API-Key": d["api_key"]}
    assert client.get(f"{V1}/me", headers=new).status_code == 200
    err(client.post(f"{V1}/api-keys/{k.id}/rotate", headers=admin), 409, "API_KEY_INACTIVE")
    r = client.post(f"{V1}/api-keys/{d['id']}/rotate", headers=admin, json={"overlap_hours": 2})
    assert r.status_code == 201
    assert client.get(f"{V1}/me", headers=new).status_code == 200  # both work during the overlap
    db.expire_all()
    left = db.get(ApiKey, uuid.UUID(d["id"])).expires_at - datetime.now(timezone.utc)
    assert timedelta(hours=1, minutes=59) < left <= timedelta(hours=2)


def test_lifecycle_is_audited(client, db, admin_user):
    admin = auth_headers(client, admin_user.email)
    kid = client.post(f"{V1}/api-keys", headers=admin, json={"name": "a"}).json()["data"]["id"]
    new = client.post(f"{V1}/api-keys/{kid}/rotate", headers=admin).json()["data"]["id"]
    client.delete(f"{V1}/api-keys/{new}", headers=admin)
    actions = [a.action for a in db.execute(select(AuditLog).where(AuditLog.action.like("api_key_%"))).scalars()]
    assert sorted(actions) == ["api_key_created", "api_key_revoked", "api_key_rotated"]


def test_key_limit_per_organization(client, db, admin_user, monkeypatch):
    monkeypatch.setattr(get_settings(), "API_KEY_MAX_PER_ORG", 2)
    admin = auth_headers(client, admin_user.email)
    codes = [client.post(f"{V1}/api-keys", headers=admin, json={"name": f"k{i}"}).status_code for i in range(3)]
    assert codes == [201, 201, 409]


@pytest.mark.parametrize("body", [{"name": ""}, {"name": "   "}, {"name": "x", "role": "ADMIN"}, {"name": "x", "expires_in_days": 0},
                                  {"name": "x", "rate_limit_per_min": 0}, {"name": "x", "surprise": 1}, {}])
def test_invalid_key_requests(client, admin_user, body):
    e = err(client.post(f"{V1}/api-keys", headers=auth_headers(client, admin_user.email), json=body), 422, "VALIDATION_ERROR")
    assert e["details"] and all(set(d) == {"field", "message"} for d in e["details"])


# --------------------------------------------- authentication, permissions

def test_missing_and_wrong_credentials(client, db, admin_user):
    r = client.get(f"{V1}/missions")
    err(r, 401, "UNAUTHENTICATED")
    assert r.headers["WWW-Authenticate"] == "Bearer"
    k, h = make_key(db, admin_user)
    raw = h["X-API-Key"]
    for bad in ("nonsense", "dmx_", "dmx_00000000_abc", raw[:-1] + ("A" if raw[-1] != "A" else "B"), f"dmx_{k.prefix}_", raw.upper()):
        err(client.get(f"{V1}/missions", headers={"X-API-Key": bad}), 401, "INVALID_API_KEY")
    err(client.get(f"{V1}/missions", headers={"Authorization": "Bearer not.a.jwt"}), 401, "INVALID_TOKEN")


def test_every_operation_requires_a_credential(client):
    """Also covers endpoints that are added later."""
    from app.main import public_api
    rate_limit.api_auth_failures_by_ip.reset()
    n = 0
    for path, ops in public_api.openapi()["paths"].items():
        for method in ops:
            url = V1 + path
            for name in ("mission_id", "drone_id", "detection_id", "report_id", "key_id"):
                url = url.replace("{" + name + "}", str(uuid.uuid4()))
            r = client.request(method, url, json={} if method in ("post", "patch") else None)
            assert r.status_code == 401, (method, path, r.status_code)
            n += 1
    assert n == 31


def test_keys_cannot_manage_keys_and_do_not_open_the_web_app_api(client, db, admin_user):
    _, h = make_key(db, admin_user, "OPERATOR")
    err(client.get(f"{V1}/api-keys", headers=h), 403, "USER_REQUIRED")
    err(client.post(f"{V1}/api-keys", headers=h, json={"name": "x"}), 403, "USER_REQUIRED")
    assert client.get("/missions", headers=h).status_code in (401, 403)
    assert client.get("/missions", headers={"Authorization": f"Bearer {h['X-API-Key']}"}).status_code == 401


def test_only_admins_manage_keys(client, db, admin_user, operator_user, observer_user):
    for u in (operator_user, observer_user):
        err(client.post(f"{V1}/api-keys", headers=auth_headers(client, u.email), json={"name": "x"}), 403, "FORBIDDEN")


def test_role_of_the_key_limits_it(client, db, admin_user):
    _, observer = make_key(db, admin_user, "OBSERVER")
    _, analyst = make_key(db, admin_user, "ANALYST")
    _, operator = make_key(db, admin_user, "OPERATOR")
    for h in (observer, analyst, operator):
        assert client.get(f"{V1}/missions", headers=h).status_code == 200
    for h in (observer, analyst):
        err(client.post(f"{V1}/missions", headers=h, json={"name": "x"}), 403, "FORBIDDEN")
    assert client.post(f"{V1}/missions", headers=operator, json={"name": "x"}).status_code == 201
    denied = db.execute(select(AuditLog).where(AuditLog.action == "access_denied")).scalars().all()
    assert len(denied) == 2 and all(a.event_metadata["api_key_prefix"] for a in denied)


def test_key_never_exceeds_its_owner(client, db, admin_user):
    _, h = make_key(db, admin_user, "OPERATOR")
    admin_user.role = "OBSERVER"  # the owner was demoted after the key was made
    db.commit()
    assert client.get(f"{V1}/me", headers=h).json()["data"]["role"] == "OBSERVER"
    err(client.post(f"{V1}/missions", headers=h, json={"name": "x"}), 403, "FORBIDDEN")
    admin_user.active = False
    db.commit()
    err(client.get(f"{V1}/me", headers=h), 401, "API_KEY_OWNER_INACTIVE")


def test_audit_names_the_key(client, db, admin_user):
    k, h = make_key(db, admin_user, "OPERATOR")
    client.post(f"{V1}/missions", headers=h, json={"name": "By key"})
    a = db.execute(select(AuditLog).where(AuditLog.action == "mission_created")).scalars().one()
    assert a.user_id == admin_user.id and a.event_metadata["api_key_id"] == str(k.id) and a.event_metadata["via"] == "public_api"


def test_other_organizations_are_invisible(client, db, organization, admin_user, sample_drone):
    from tests.s78_support import seed_mission
    from app.models import Detection
    m, _ = seed_mission(db, organization, n_drones=1, duration_s=20, with_detections=1)
    det = db.execute(select(Detection)).scalars().first()
    k, _ = make_key(db, admin_user)
    _, stranger = other_org_admin(db)
    _, h = make_key(db, stranger, "OPERATOR")
    for path in ("missions", "drones", "detections", "reports"):
        assert client.get(f"{V1}/{path}", headers=h).json()["pagination"]["total"] == 0, path
    assert client.get(f"{V1}/fleet", headers=h).json()["data"]["drones_total"] == 0
    for method, path in (("GET", f"missions/{m.id}"), ("PATCH", f"missions/{m.id}"), ("POST", f"missions/{m.id}/plan"), ("POST", f"missions/{m.id}/start"),
                         ("POST", f"missions/{m.id}/pause"), ("POST", f"missions/{m.id}/cancel"), ("GET", f"missions/{m.id}/status"),
                         ("GET", f"missions/{m.id}/events"), ("GET", f"missions/{m.id}/reports"), ("POST", f"missions/{m.id}/reports"),
                         ("GET", f"drones/{sample_drone.id}"), ("GET", f"drones/{sample_drone.id}/telemetry"),
                         ("GET", f"drones/{sample_drone.id}/telemetry/history"), ("GET", f"detections/{det.id}"), ("GET", f"detections/{det.id}/media")):
        r = client.request(method, f"{V1}/{path}", headers=h, json={} if method != "GET" else None)
        assert r.status_code == 404, (method, path, r.status_code, r.text)
    r = client.delete(f"{V1}/api-keys/{k.id}", headers=auth_headers(client, stranger.email))
    err(r, 404, "API_KEY_NOT_FOUND")


# ------------------------------------------------------------ rate limits

def test_limit_per_key_with_headers(client, db, admin_user):
    _, a = make_key(db, admin_user, rate=3)
    _, b = make_key(db, admin_user, rate=3)
    left = []
    for _ in range(3):
        r = client.get(f"{V1}/me", headers=a)
        assert r.status_code == 200 and r.headers["X-RateLimit-Limit"] == "3"
        left.append(r.headers["X-RateLimit-Remaining"])
    assert left == ["2", "1", "0"]
    r = client.get(f"{V1}/me", headers=a)
    err(r, 429, "RATE_LIMITED")
    assert 1 <= int(r.headers["Retry-After"]) <= 60 and r.headers["X-RateLimit-Remaining"] == "0"
    assert client.get(f"{V1}/me", headers=b).status_code == 200  # another key is not affected


def test_limit_per_organization(client, db, admin_user, monkeypatch):
    monkeypatch.setattr(get_settings(), "PUBLIC_API_ORG_RATE_PER_MIN", 4)
    _, a = make_key(db, admin_user)
    _, b = make_key(db, admin_user)
    codes = [client.get(f"{V1}/me", headers=h).status_code for h in (a, b, a, b, a, b)]
    assert codes == [200, 200, 200, 200, 429, 429]
    _, stranger = other_org_admin(db)
    _, c = make_key(db, stranger)
    assert client.get(f"{V1}/me", headers=c).status_code == 200


def test_sensitive_operations_have_a_lower_limit(client, db, admin_user, monkeypatch):
    monkeypatch.setattr(get_settings(), "PUBLIC_API_SENSITIVE_PER_MIN", 2)
    _, h = make_key(db, admin_user, "OPERATOR")
    mid = client.post(f"{V1}/missions", headers=h, json={"name": "x"}).json()["data"]["id"]
    codes = [client.post(f"{V1}/missions/{mid}/plan", headers=h).status_code for _ in range(3)]
    assert codes == [422, 422, 429]
    assert client.get(f"{V1}/missions/{mid}", headers=h).status_code == 200


def test_guessing_keys_is_throttled(client, db, admin_user, monkeypatch):
    monkeypatch.setattr(get_settings(), "PUBLIC_API_AUTH_FAILURES_PER_MIN", 3)
    codes = [client.get(f"{V1}/me", headers={"X-API-Key": f"dmx_{i:08x}_x"}).status_code for i in range(5)]
    assert codes == [401, 401, 401, 429, 429]
