"""Central role -> permission matrix (Sprint 9.3).

The backend is the only authority: every protected route depends on
``RequirePermission`` (or the older ``RequireRole`` gates, which are expressed
in the same roles). The frontend receives the caller's permission list from
``/auth/me`` purely to hide what the server would refuse anyway.

Roles
    ADMIN     everything, including users, organization, plugins, audit log
    OPERATOR  fleet + mission operations, geofences, landing sites, system health
    ANALYST   read everything operational, analytics + report/export creation
    OBSERVER  read-only operational views
"""
from __future__ import annotations

ROLES = ("ADMIN", "OPERATOR", "ANALYST", "OBSERVER")
ALL = set(ROLES)
OPS = {"ADMIN", "OPERATOR"}

PERMISSIONS: dict[str, set[str]] = {
    # operational reads
    "fleet.view": ALL,
    "missions.view": ALL,
    "analytics.view": ALL,
    "notifications.view": ALL,
    "geofences.view": ALL,
    "organization.view": ALL,
    # operational writes
    "fleet.manage": OPS,
    "missions.manage": OPS,
    "geofences.manage": OPS,
    "sites.manage": OPS,
    "offline.sync": OPS,
    # analysis outputs
    "analytics.export": {"ADMIN", "OPERATOR", "ANALYST"},
    "reports.create": {"ADMIN", "OPERATOR", "ANALYST"},
    # platform administration
    "system.view": OPS,
    "plugins.view": OPS,
    "plugins.manage": {"ADMIN"},
    "organization.manage": {"ADMIN"},
    "users.view": {"ADMIN"},
    "users.manage": {"ADMIN"},
    "audit.view": {"ADMIN"},
    "audit.export": {"ADMIN"},
    "api_keys.manage": {"ADMIN"},
}


def has_permission(role: str | None, permission: str) -> bool:
    if permission not in PERMISSIONS:
        raise KeyError(f"unknown permission {permission!r}")
    return role in PERMISSIONS[permission]


def permissions_for(role: str | None) -> list[str]:
    return sorted(p for p, roles in PERMISSIONS.items() if role in roles)


def roles_with(permission: str) -> set[str]:
    return set(PERMISSIONS[permission])
