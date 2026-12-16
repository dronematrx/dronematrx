"""Sprint 9.2 (settings: organization, users & roles, plugins, system health, audit log)
and 9.3 (RBAC enforcement, organization isolation, token revocation, rate limiting)."""
from __future__ import annotations

import csv
import io
import uuid

import pytest
from fastapi.routing import APIRoute
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.api.deps import get_current_user
from app.core.permissions import PERMISSIONS, permissions_for
from app.main import app
from app.models import AuditLog, Organization, User
from tests.conftest import _make_user, auth_headers

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def _other_org(db) -> Organization:
    o = Organization(name="Other Org", slug=f"other-{uuid.uuid4().hex[:6]}")
    db.add(o)
    db.commit()
    return o


def _audit(db, action: str) -> list[AuditLog]:
    return db.execute(select(AuditLog).where(AuditLog.action == action)).scalars().all()


# ------------------------------------------------------------------ route inventory

PUBLIC = {("POST", "/auth/login"), ("POST", "/auth/accept-invite"), ("GET", "/health"),
          ("GET", "/missions/files/{token}"), ("GET", "/files/{token}")}


def _depends_on_auth(dependant) -> bool:
    for d in dependant.dependencies:
        if d.call is get_current_user or _depends_on_auth(d):
            return True
    return False


def test_every_api_route_requires_authentication_except_the_public_ones():
    unprotected = []
    for r in app.routes:
        if not isinstance(r, APIRoute):
            continue
        for m in r.methods - {"HEAD", "OPTIONS"}:
            if (m, r.path) in PUBLIC or r.path.startswith(("/docs", "/openapi", "/redoc")):
                continue
            if r.path.endswith("/{token}") or "/files/" in r.path:
                continue  # signed-link downloads: the HMAC token is the credential (Sprint 7.3)
            if not _depends_on_auth(r.dependant):
                unprotected.append(f"{m} {r.path}")
    assert unprotected == [], f"routes without authentication: {unprotected}"


def test_unauthenticated_requests_are_refused(client):
    for path in ("/organization", "/users", "/audit-logs", "/plugins", "/system/health", "/notifications", "/analytics/kpis",
                 "/offline/snapshot", "/missions", "/drones", "/geofences"):
        assert client.get(path).status_code == 401, path


def test_permission_matrix_and_me(client, admin_user, operator_user, observer_user):
    for u, must, must_not in ((admin_user, {"users.manage", "audit.view", "plugins.manage"}, set()),
                              (operator_user, {"geofences.manage", "system.view"}, {"users.view", "audit.view", "plugins.manage", "organization.manage"}),
                              (observer_user, {"analytics.view"}, {"geofences.manage", "analytics.export", "offline.sync", "system.view"})):
        me = client.get("/auth/me", headers=auth_headers(client, u.email)).json()
        assert must <= set(me["permissions"]) and not (must_not & set(me["permissions"]))
        assert me["permissions"] == permissions_for(u.role)
    assert all(roles <= {"ADMIN", "OPERATOR", "ANALYST", "OBSERVER"} for roles in PERMISSIONS.values())
    assert all("ADMIN" in roles for roles in PERMISSIONS.values()), "ADMIN must hold every permission"


@pytest.mark.parametrize("method,path,body", [
    ("get", "/users", None), ("post", "/users", {"email": "x@y.io", "full_name": "X", "role": "OBSERVER", "password": "Abcdefgh12!"}),
    ("get", "/audit-logs", None), ("get", "/audit-logs/export.csv", None), ("patch", "/organization", {"name": "Hacked"}),
    ("patch", "/plugins/map_tiles", {"config": {"attribution": "x"}}), ("post", "/users/invitations", {"email": "z@y.io", "role": "ADMIN"}),
])
def test_operator_cannot_use_admin_apis(client, operator_user, method, path, body):
    h = auth_headers(client, operator_user.email)
    r = getattr(client, method)(path, headers=h, **({"json": body} if body is not None else {}))
    assert r.status_code == 403, r.text


def test_denied_writes_are_audited(client, db, observer_user):
    h = auth_headers(client, observer_user.email)
    assert client.patch("/organization", headers=h, json={"name": "x"}).status_code == 403
    rows = [a for a in _audit(db, "access_denied") if a.user_id == observer_user.id]
    assert rows and rows[-1].outcome == "denied" and rows[-1].organization_id == observer_user.organization_id
    assert rows[-1].event_metadata["path"] == "/organization"


def test_observer_cannot_edit_geofences_or_missions(client, observer_user):
    h = auth_headers(client, observer_user.email)
    gj = {"type": "Polygon", "coordinates": [[[72.65, 23.24], [72.651, 23.24], [72.651, 23.241], [72.65, 23.24]]]}
    assert client.post("/geofences", headers=h, json={"name": "g", "type": "exclusion", "geometry": gj}).status_code == 403
    assert client.post("/missions", headers=h, json={"name": "m", "mission_type": "SAR"}).status_code == 403


# ------------------------------------------------------------------ tokens / sessions

def test_logout_revokes_the_token(client, operator_user):
    h = auth_headers(client, operator_user.email)
    assert client.get("/auth/me", headers=h).status_code == 200
    assert client.post("/auth/logout", headers=h).status_code == 204
    assert client.get("/auth/me", headers=h).status_code == 401


def test_login_rate_limit_per_account(client, operator_user):
    for _ in range(10):
        assert client.post("/auth/login", json={"email": operator_user.email, "password": "wrong-password1"}).status_code == 401
    r = client.post("/auth/login", json={"email": operator_user.email, "password": "Password123!"})
    assert r.status_code == 429 and "Retry-After" in r.headers


def test_failed_login_is_audited_without_password(client, db, operator_user):
    client.post("/auth/login", json={"email": operator_user.email, "password": "secret-guess-99"})
    row = _audit(db, "login_failed")[-1]
    assert row.outcome == "failure" and "secret-guess-99" not in str(row.event_metadata)


# ------------------------------------------------------------------ organization

def test_organization_settings_persist_validate_and_audit(client, db, admin_user, observer_user):
    h = auth_headers(client, admin_user.email)
    r = client.patch("/organization", headers=h, json={"name": "Matrx Ops", "timezone": "Asia/Kolkata", "contact_email": "ops@example.com",
                                                        "operational_defaults": {"default_altitude_m": 60}, "preferences": {"units": "metric"}})
    assert r.status_code == 200, r.text
    again = client.get("/organization", headers=auth_headers(client, observer_user.email)).json()  # persisted, readable by all roles
    assert again["name"] == "Matrx Ops" and again["timezone"] == "Asia/Kolkata" and again["operational_defaults"]["default_altitude_m"] == 60
    for bad in ({"timezone": "Mars/Base"}, {"contact_email": "nope"}, {"website": "javascript:alert(1)"},
                {"operational_defaults": {"default_altitude_m": 500}}, {"preferences": {"evil": 1}}, {"name": ""}):
        assert client.patch("/organization", headers=h, json=bad).status_code == 422, bad
    row = _audit(db, "organization_updated")[-1]
    assert row.event_metadata["after"]["name"] == "Matrx Ops"


def test_logo_upload_accepts_png_and_rejects_svg_and_spoofed(client, admin_user):
    h = auth_headers(client, admin_user.email)
    ok = client.put("/organization/logo", headers=h, files={"file": ("l.png", PNG, "image/png")})
    assert ok.status_code == 204, ok.text
    got = client.get("/organization/logo", headers=h)
    assert got.status_code == 200 and got.content == PNG and got.headers["x-content-type-options"] == "nosniff"
    assert client.put("/organization/logo", headers=h, files={"file": ("l.svg", b"<svg onload=alert(1)>", "image/svg+xml")}).status_code == 422
    assert client.put("/organization/logo", headers=h, files={"file": ("l.png", b"<html>", "image/png")}).status_code == 422


# ------------------------------------------------------------------ users & roles

def test_user_lifecycle_and_guards(client, db, admin_user):
    h = auth_headers(client, admin_user.email)
    r = client.post("/users", headers=h, json={"email": "New.Pilot@Example.com", "full_name": "New Pilot", "role": "OPERATOR", "password": "Flight-plan-42"})
    assert r.status_code == 201, r.text
    uid = r.json()["id"]
    assert r.json()["email"] == "new.pilot@example.com"
    assert client.post("/users", headers=h, json={"email": "new.pilot@example.com", "full_name": "x", "role": "OPERATOR",
                                                  "password": "Flight-plan-42"}).status_code == 409
    assert client.post("/users", headers=h, json={"email": "weak@example.com", "full_name": "x", "role": "OPERATOR", "password": "short"}).status_code == 422
    pilot = auth_headers(client, "new.pilot@example.com", "Flight-plan-42")
    # role change takes effect immediately: the old token is revoked
    assert client.patch(f"/users/{uid}", headers=h, json={"role": "OBSERVER"}).json()["role"] == "OBSERVER"
    assert client.get("/auth/me", headers=pilot).status_code == 401
    # deactivate -> cannot log in
    assert client.patch(f"/users/{uid}", headers=h, json={"active": False}).status_code == 200
    assert client.post("/auth/login", json={"email": "new.pilot@example.com", "password": "Flight-plan-42"}).status_code == 401
    acts = {a.action for a in db.execute(select(AuditLog).where(AuditLog.resource_id == uid)).scalars()}
    assert {"user_created", "user_role_changed", "user_deactivated"} <= acts
    # delete needs the e-mail as confirmation
    assert client.delete(f"/users/{uid}", headers=h, params={"confirm": "wrong"}).status_code == 400
    assert client.delete(f"/users/{uid}", headers=h, params={"confirm": "new.pilot@example.com"}).status_code == 204
    assert db.get(User, uuid.UUID(uid)) is None
    assert _audit(db, "user_deleted")[-1].event_metadata["email"] == "new.pilot@example.com"


def test_last_admin_and_self_modification_are_blocked(client, db, admin_user):
    h = auth_headers(client, admin_user.email)
    me = str(admin_user.id)
    assert client.patch(f"/users/{me}", headers=h, json={"role": "OPERATOR"}).status_code == 403
    assert client.patch(f"/users/{me}", headers=h, json={"active": False}).status_code == 403
    assert client.delete(f"/users/{me}", headers=h, params={"confirm": admin_user.email}).status_code == 403
    other = _make_user(db, db.get(Organization, admin_user.organization_id), "ADMIN")
    # with a second admin, demoting the other one is fine, but then that one is the last
    assert client.patch(f"/users/{other.id}", headers=h, json={"role": "OPERATOR"}).status_code == 200
    h2 = auth_headers(client, _make_user(db, db.get(Organization, admin_user.organization_id), "ADMIN").email)
    assert client.patch(f"/users/{me}", headers=h2, json={"active": False}).status_code == 200  # another admin remains (the caller)


def test_users_of_another_organization_are_invisible(client, db, admin_user):
    o = _other_org(db)
    stranger = _make_user(db, o, "OPERATOR")
    h = auth_headers(client, admin_user.email)
    assert str(stranger.id) not in {u["id"] for u in client.get("/users", headers=h).json()["users"]}
    for call in (lambda: client.patch(f"/users/{stranger.id}", headers=h, json={"role": "ADMIN"}),
                 lambda: client.get(f"/users/{stranger.id}/activity", headers=h),
                 lambda: client.delete(f"/users/{stranger.id}", headers=h, params={"confirm": stranger.email})):
        assert call().status_code == 404


def test_invitation_flow(client, db, admin_user):
    h = auth_headers(client, admin_user.email)
    r = client.post("/users/invitations", headers=h, json={"email": "invitee@example.com", "full_name": "In Vitee", "role": "ANALYST"})
    assert r.status_code == 201
    token = r.json()["token"]
    listed = client.get("/users", headers=h).json()["invitations"]
    assert listed[0]["state"] == "pending" and "token" not in listed[0]  # never listed again
    assert client.post("/auth/accept-invite", json={"token": token, "password": "short"}).status_code == 422
    ok = client.post("/auth/accept-invite", json={"token": token, "password": "Analyst-pass-7"})
    assert ok.status_code == 200 and ok.json()["user"]["role"] == "ANALYST"
    assert client.post("/auth/accept-invite", json={"token": token, "password": "Analyst-pass-7"}).status_code == 400  # single use
    assert client.post("/auth/accept-invite", json={"token": "x" * 43, "password": "Analyst-pass-7"}).status_code == 400
    stored = db.execute(text("SELECT token_hash FROM user_invitations WHERE email = 'invitee@example.com'")).scalar_one()
    assert token not in stored and len(stored) == 64


# ------------------------------------------------------------------ audit log

def test_audit_log_filter_search_paginate_export(client, db, admin_user, operator_user):
    h = auth_headers(client, admin_user.email)
    auth_headers(client, operator_user.email)  # a login row for the operator
    client.patch("/organization", headers=h, json={"description": "=HYPERLINK(\"http://evil\")"})
    page = client.get("/audit-logs", headers=h, params={"page_size": 2}).json()
    assert page["total"] >= 3 and len(page["items"]) == 2 and "login" in page["facets"]["actions"]
    only = client.get("/audit-logs", headers=h, params={"action": "login", "user_id": str(operator_user.id)}).json()
    assert only["total"] == 1 and only["items"][0]["user_email"] == operator_user.email
    assert client.get("/audit-logs", headers=h, params={"q": "HYPERLINK"}).json()["total"] == 1
    assert client.get("/audit-logs", headers=h, params={"q": "'; DROP TABLE audit_logs; --"}).status_code == 200
    r = client.get("/audit-logs/export.csv", headers=h, params={"action": "organization_updated"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    rows = list(csv.reader(io.StringIO(r.text)))
    assert rows[0][:3] == ["event_id", "timestamp_utc", "user_id"] and len(rows) == 2
    assert _audit(db, "audit_log_exported")


def test_audit_log_is_org_scoped(client, db, admin_user):
    o = _other_org(db)
    stranger = _make_user(db, o, "ADMIN")
    auth_headers(client, stranger.email)
    items = client.get("/audit-logs", headers=auth_headers(client, admin_user.email), params={"page_size": 200}).json()["items"]
    assert all(i["organization_id"] == str(admin_user.organization_id) for i in items)


def test_audit_log_is_append_only_in_the_database(client, db, admin_user):
    auth_headers(client, admin_user.email)
    row = _audit(db, "login")[-1]
    with pytest.raises(DBAPIError):
        with db.begin_nested():
            db.execute(text("UPDATE audit_logs SET action = 'tampered' WHERE id = :id"), {"id": row.id})
    with pytest.raises(DBAPIError):
        with db.begin_nested():
            db.execute(text("DELETE FROM audit_logs WHERE id = :id"), {"id": row.id})
    assert not any(r.methods & {"PUT", "PATCH", "DELETE"} for r in app.routes if isinstance(r, APIRoute) and r.path.startswith("/audit-logs"))


# ------------------------------------------------------------------ plugins

def test_plugins_never_expose_secrets_and_validate_config(client, admin_user, operator_user):
    from app.core.config import get_settings
    s = get_settings()
    h = auth_headers(client, admin_user.email)
    body = client.get("/plugins", headers=h).text
    for secret in (s.MINIO_SECRET_KEY, s.MEDIAMTX_PASS):
        assert secret and secret not in body
    plugins = {p["key"]: p for p in client.get("/plugins", headers=h).json()}
    assert {"px4_sim", "mediamtx", "object_storage", "nats", "hwbridge", "onnx_perception", "map_tiles"} <= set(plugins)
    assert plugins["object_storage"]["secrets"] == [{"name": "MINIO_SECRET_KEY", "configured": True}]
    # OSM forbids bulk prefetch
    r = client.patch("/plugins/map_tiles", headers=h, json={"config": {"offline_prefetch": True}})
    assert r.status_code == 422 and "OpenStreetMap" in r.json()["detail"] or "openstreetmap" in r.json()["detail"]
    assert client.patch("/plugins/map_tiles", headers=h, json={"config": {"tile_url": "javascript:alert(1)"}}).status_code == 422
    ok = client.patch("/plugins/map_tiles", headers=h, json={"config": {"tile_url": "https://tiles.example.com/{z}/{x}/{y}.png", "offline_prefetch": True}})
    assert ok.status_code == 200 and ok.json()["config"]["offline_prefetch"] is True
    assert client.get("/plugins/map_tiles/client-config", headers=auth_headers(client, operator_user.email)).json()["tile_url"].startswith("https://tiles.example.com")
    assert client.post("/plugins/map_tiles/validate", headers=h, json={"config": {"max_cached_tiles": 5}}).status_code == 422
    # core infrastructure cannot be switched off; disabling needs confirmation
    assert client.patch("/plugins/nats", headers=h, json={"enabled": False, "confirm": True}).status_code == 409
    assert client.patch("/plugins/px4_sim", headers=h, json={"enabled": False}).status_code == 428


def test_disabled_simulation_plugin_blocks_new_sessions(client, db, admin_user):
    h = auth_headers(client, admin_user.email)
    assert client.patch("/plugins/px4_sim", headers=h, json={"enabled": False, "confirm": True}).json()["enabled"] is False
    r = client.post("/simulations", headers=h, json={"mission_id": str(uuid.uuid4())})
    assert r.status_code == 409 and "disabled" in r.json()["detail"]
    assert _audit(db, "plugin_disabled")


def test_plugin_test_failure_raises_a_notification(client, db, admin_user, monkeypatch):
    from app.services import plugins
    monkeypatch.setattr(plugins.REGISTRY["hwbridge"], "test", lambda cfg: (False, "unreachable (ConnectError)"))
    h = auth_headers(client, admin_user.email)
    r = client.post("/plugins/hwbridge/test", headers=h).json()
    assert r["ok"] is False and r["status"] == "down" and r["last_error"].startswith("unreachable")
    notes = client.get("/notifications", headers=h, params={"category": "plugin"}).json()["items"]
    assert notes and notes[0]["title"].endswith("Hardware bridge")


# ------------------------------------------------------------------ system health

def test_system_health_probes_components(client, db, operator_user, observer_user, monkeypatch):
    from app.services import system_health as sh
    from tests.s78_support import session_factory_for
    svc = sh.HealthService(session_factory_for(db))
    monkeypatch.setattr(app.state, "health", svc, raising=False)
    monkeypatch.setattr(sh, "check_simulation", lambda: sh._result("simulation", "Simulation host", "down", "unreachable: ConnectError"))
    monkeypatch.setattr(sh, "check_video", lambda: sh._result("video", "Video relay", "ok", "2 active path(s)", 3.0))
    r = client.get("/system/health", headers=auth_headers(client, operator_user.email), params={"refresh": True})
    assert r.status_code == 200, r.text
    comps = {c["name"]: c for c in r.json()["components"]}
    assert comps["database"]["status"] == "ok" and comps["database"]["latency_ms"] is not None
    assert comps["simulation"]["status"] == "down" and r.json()["overall"] == "degraded"
    assert comps["redis"]["status"] == "not_used"
    assert comps["nats"]["status"] in ("disabled", "down")  # runtime is off in tests: never reported ok
    assert client.get("/system/health", headers=auth_headers(client, observer_user.email)).status_code == 403
