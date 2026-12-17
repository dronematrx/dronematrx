"""One error format for the whole public API:

    {"error": {"code": "MISSION_NOT_FOUND", "message": "...", "details": ..., "request_id": "..."}}

Service exceptions keep their own codes. Messages of server-side failures are
replaced by a generic one, and addresses or file paths are removed from the rest,
so a response never describes our infrastructure.
"""
from __future__ import annotations

import logging
import re
from typing import Any

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.services.api_keys import ApiKeyError
from app.services.mission_control.commands import CommandError
from app.services.mission_control.detections import DetectionError
from app.services.mission_planning_service import MissionLockedError, PlanningError
from app.services.mission_service import MissionNotFoundError
from app.services.mission_state_service import InvalidTransitionError, TransitionBlockedError
from app.services.replay.timeline import ReplayError
from app.services.reports.jobs import ReportError
from app.services.simulation.orchestrator import SimulationError
from app.services.simulation.simhost import SimhostError
from app.services.storage import StorageError

logger = logging.getLogger("dronematrx.public_api")

DEFAULT_CODES = {400: "BAD_REQUEST", 401: "UNAUTHENTICATED", 403: "FORBIDDEN", 404: "NOT_FOUND", 405: "METHOD_NOT_ALLOWED",
                 409: "CONFLICT", 413: "TOO_LARGE", 422: "VALIDATION_ERROR", 429: "RATE_LIMITED", 500: "INTERNAL_ERROR", 503: "UNAVAILABLE"}
_PRIVATE = re.compile(r"""(?ix) \b[a-z][a-z0-9+.-]*://[^\s'")]+          # URLs
                          | \b(?:\d{1,3}\.){3}\d{1,3}(?::\d+)? | \blocalhost(?::\d+)?  # addresses
                          | \b[a-z]:\\[^\s'"]+ | (?<![\w./])/(?:[\w.-]+/)+[\w.-]+      # file paths
                          """)


class PublicError(Exception):
    def __init__(self, status: int, code: str, message: str, details: Any = None, headers: dict[str, str] | None = None):
        super().__init__(message)
        self.status, self.code, self.message, self.details, self.headers = status, code, message, details, headers


def scrub(text: str) -> str:
    return _PRIVATE.sub("[redacted]", text)


def error_response(request: Request, status: int, code: str, message: str, details: Any = None, headers: Any = None) -> JSONResponse:
    if status >= 500:
        message, details = ("The service is temporarily unavailable; try again later" if status == 503 else "Internal error"), None
    return JSONResponse(status_code=status, headers=headers, content={"error": {
        "code": code, "message": scrub(str(message)), "details": jsonable_encoder(details) if details else None,
        "request_id": getattr(request.state, "request_id", None)}})


def install(app: FastAPI) -> None:
    @app.exception_handler(PublicError)
    async def _public(request: Request, exc: PublicError):
        return error_response(request, exc.status, exc.code, exc.message, exc.details, exc.headers)

    @app.exception_handler(StarletteHTTPException)
    async def _http(request: Request, exc: StarletteHTTPException):
        return error_response(request, exc.status_code, DEFAULT_CODES.get(exc.status_code, "ERROR"), exc.detail, None, getattr(exc, "headers", None))

    @app.exception_handler(RequestValidationError)
    @app.exception_handler(ValidationError)
    async def _validation(request: Request, exc: Any):
        fields = [{"field": ".".join(str(p) for p in e["loc"] if p != "body") or "body", "message": e["msg"]} for e in exc.errors()]
        return error_response(request, 422, "VALIDATION_ERROR", "The request is not valid", fields)

    @app.exception_handler(MissionNotFoundError)
    async def _mission(request: Request, exc: MissionNotFoundError):
        return error_response(request, 404, "MISSION_NOT_FOUND", "Mission not found")

    @app.exception_handler(MissionLockedError)
    async def _locked(request: Request, exc: MissionLockedError):
        return error_response(request, 409, "MISSION_LOCKED", str(exc))

    @app.exception_handler(InvalidTransitionError)
    async def _transition(request: Request, exc: InvalidTransitionError):
        return error_response(request, 409, "INVALID_TRANSITION", str(exc), {"status": exc.current, "requested": exc.target})

    @app.exception_handler(TransitionBlockedError)
    async def _blocked(request: Request, exc: TransitionBlockedError):
        return error_response(request, 409, "MISSION_NOT_READY", str(exc), [{"code": c["code"], "message": c["message"]} for c in exc.checks])

    @app.exception_handler(PlanningError)
    async def _planning(request: Request, exc: PlanningError):
        return error_response(request, 422, exc.code, exc.message)

    @app.exception_handler(ApiKeyError)
    @app.exception_handler(CommandError)
    @app.exception_handler(DetectionError)
    @app.exception_handler(ReplayError)
    @app.exception_handler(ReportError)
    @app.exception_handler(SimulationError)
    async def _service(request: Request, exc: Any):
        return error_response(request, exc.status, exc.code, exc.message)

    @app.exception_handler(StorageError)
    async def _storage(request: Request, exc: StorageError):
        logger.warning("storage error: %s", exc)
        return error_response(request, 503, "STORAGE_UNAVAILABLE", "")

    @app.exception_handler(SimhostError)
    async def _simhost(request: Request, exc: SimhostError):
        logger.warning("simulation host error: %s", exc)
        return error_response(request, 503, "SIMULATION_UNAVAILABLE", "")

    @app.exception_handler(SQLAlchemyError)
    async def _db(request: Request, exc: SQLAlchemyError):
        logger.error("database error in %s %s", request.method, request.url.path, exc_info=exc)
        return error_response(request, 503, "UNAVAILABLE", "")

    @app.exception_handler(Exception)
    async def _any(request: Request, exc: Exception):
        logger.error("unhandled error in %s %s", request.method, request.url.path, exc_info=exc)
        return error_response(request, 500, "INTERNAL_ERROR", "")
