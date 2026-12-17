"""Public, versioned API (Sprint 11), mounted at /api/v1 by app.main.

It is a separate FastAPI application so that it has its own OpenAPI document,
error format, limits and compatibility promise. It contains no business logic:
the routes call the same services as the web app's internal routes.
"""
from __future__ import annotations

import logging
import re
import time
import uuid

from fastapi import FastAPI, Request
from fastapi.openapi.utils import get_openapi
from fastapi.routing import APIRoute

from app.api.v1 import detections, errors, fleet, keys, missions, openapi30, reports, stream
from app.api.v1.deps import Require
from app.core.logging import log_event
from app.core.permissions import ROLES, roles_with

logger = logging.getLogger("dronematrx.public_api")
API_VERSION = "1.0.0"
PREFIX = "/api/v1"

DESCRIPTION = """
REST API for applications that work with a Drone MatrX organization: missions, fleet, detections and reports.

**Authentication.** Send an API key in `X-API-Key`, or a user's access token in `Authorization: Bearer`.
Administrators create keys in *Settings > API Keys*. Every credential sees only its own organization.

**Responses.** One resource is returned as `{"data": {...}}`, a list as `{"data": [...], "pagination": {...}}`,
an error as `{"error": {"code", "message", "details", "request_id"}}`. All times are UTC.

**Limits.** `X-RateLimit-Limit`, `X-RateLimit-Remaining` and `X-RateLimit-Reset` (seconds) describe the credential's
budget. A `429` response has `Retry-After`.

**Real aircraft.** This API never commands real aircraft; a person does that in Mission Control.

**Live data.** Telemetry and events are streamed over a WebSocket at `/api/v1/stream` (see the developer documentation).
"""
TAGS = [
    {"name": "Missions", "description": "Create, plan and control missions. The usual order is create, plan, start."},
    {"name": "Fleet", "description": "The fleet as a whole."},
    {"name": "Drones", "description": "Individual drones and their telemetry."},
    {"name": "Detections", "description": "What the perception models reported, and the operator's review of it."},
    {"name": "Reports", "description": "Mission reports as PDF, JSON and CSV."},
    {"name": "API keys", "description": "Credentials for external applications. Administrators only, except `GET /me`."},
]


def _operation_id(route: APIRoute) -> str:
    return re.sub(r"_(.)", lambda m: m.group(1).upper(), route.name)


public_api = FastAPI(title="Drone MatrX API", version=API_VERSION, description=DESCRIPTION, openapi_tags=TAGS, docs_url="/docs", redoc_url=None,
                     openapi_url="/openapi.json", generate_unique_id_function=_operation_id,
                     swagger_ui_parameters={"displayRequestDuration": True, "docExpansion": "list"})
for _r in (missions.router, fleet.router, detections.router, reports.router, keys.router, stream.router):
    public_api.include_router(_r)
errors.install(public_api)


@public_api.middleware("http")
async def _request_context(request: Request, call_next):
    """Request id, rate-limit headers and one structured log line per request."""
    t0 = time.perf_counter()
    request.state.request_id = uuid.uuid4().hex
    response = await call_next(request)
    response.headers["X-Request-ID"] = request.state.request_id
    rate = getattr(request.state, "rate", None)
    if rate is not None:
        for name, value in zip(("Limit", "Remaining", "Reset"), rate):
            response.headers[f"X-RateLimit-{name}"] = str(int(-(-value // 1)))
    response.headers.setdefault("Cache-Control", "no-store")
    log_event(logger, "api.request", method=request.method, path=request.url.path, status=response.status_code,
              ms=round((time.perf_counter() - t0) * 1000, 1), credential=getattr(request.state, "credential", None),
              request_id=request.state.request_id)
    return response


def _openapi() -> dict:
    if public_api.openapi_schema is None:
        doc = get_openapi(title=public_api.title, version=public_api.version, description=public_api.description, routes=public_api.routes, tags=TAGS,
                          servers=[{"url": PREFIX, "description": "This server"}])
        for unused in ("HTTPValidationError", "ValidationError"):
            doc["components"]["schemas"].pop(unused, None)
        for r in public_api.routes:  # which roles may call each operation, from the gate itself
            gate = next((d.call for d in r.dependant.dependencies if isinstance(d.call, Require)), None) if isinstance(r, APIRoute) else None
            if gate is not None:
                op = doc["paths"][r.path][next(iter(r.methods)).lower()]
                op["x-permission"], op["x-roles"] = gate.permission, [x for x in ROLES if x in roles_with(gate.permission)]
                op["x-sensitive"], op["x-users-only"] = gate.sensitive, gate.users_only
        public_api.openapi_schema = openapi30.convert(doc)
    return public_api.openapi_schema


public_api.openapi = _openapi  # type: ignore[method-assign]
