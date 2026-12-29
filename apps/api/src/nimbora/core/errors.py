"""RFC 9457 problem details and exception handlers."""

from __future__ import annotations

import json
from http import HTTPStatus

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import Response
from starlette.types import Scope

PROBLEM_CONTENT_TYPE = "application/problem+json"
PROBLEM_TYPE_PREFIX = "urn:nimbora:problem:"

_STATUS_CODES: dict[int, str] = {
    400: "bad-request",
    401: "unauthorized",
    403: "forbidden",
    404: "not-found",
    405: "method-not-allowed",
    409: "conflict",
    413: "payload-too-large",
    415: "unsupported-media-type",
    422: "validation-error",
    429: "rate-limited",
    500: "internal-error",
    501: "not-implemented",
    503: "service-unavailable",
}


class ValidationIssue(BaseModel):
    model_config = ConfigDict(frozen=True)

    loc: list[str | int]
    msg: str
    type: str


class Problem(BaseModel):
    """Problem details object (RFC 9457) with Nimbora extensions."""

    model_config = ConfigDict(frozen=True)

    type: str
    title: str
    status: int
    detail: str | None = None
    instance: str | None = None
    request_id: str | None = None
    errors: list[ValidationIssue] | None = None


class NimboraError(Exception):
    """Base class for expected, client-facing domain errors."""

    status_code: int = 400
    code: str = "bad-request"
    title: str = "Bad request"

    def __init__(self, detail: str | None = None, *, headers: dict[str, str] | None = None) -> None:
        super().__init__(detail or self.title)
        self.detail = detail
        self.headers = headers


class UnauthorizedError(NimboraError):
    status_code = 401
    code = "unauthorized"
    title = "Authentication required"

    def __init__(self, detail: str | None = None) -> None:
        super().__init__(detail, headers={"WWW-Authenticate": "Bearer"})


class ForbiddenError(NimboraError):
    status_code = 403
    code = "forbidden"
    title = "Permission denied"


class NotFoundError(NimboraError):
    status_code = 404
    code = "not-found"
    title = "Not Found"


class ConflictError(NimboraError):
    status_code = 409
    code = "conflict"
    title = "Conflict"


class RateLimitedError(NimboraError):
    status_code = 429
    code = "rate-limited"
    title = "Too many requests"

    def __init__(self, *, retry_after: int) -> None:
        super().__init__(
            "Too many attempts. Try again later.", headers={"Retry-After": str(retry_after)}
        )


class ServiceUnavailableError(NimboraError):
    status_code = 503
    code = "service-unavailable"
    title = "Service unavailable"


def problem_code_for_status(status: int) -> str:
    return _STATUS_CODES.get(status, "error")


def build_problem(
    status: int,
    *,
    scope: Scope,
    code: str | None = None,
    title: str | None = None,
    detail: str | None = None,
    errors: list[ValidationIssue] | None = None,
) -> Problem:
    state = scope.get("state") or {}
    return Problem(
        type=PROBLEM_TYPE_PREFIX + (code or problem_code_for_status(status)),
        title=title or HTTPStatus(status).phrase,
        status=status,
        detail=detail,
        instance=scope.get("path"),
        request_id=state.get("request_id"),
        errors=errors,
    )


def problem_body(problem: Problem) -> bytes:
    return json.dumps(problem.model_dump(exclude_none=True), separators=(",", ":")).encode()


def problem_response(problem: Problem, headers: dict[str, str] | None = None) -> Response:
    return Response(
        content=problem_body(problem),
        status_code=problem.status,
        media_type=PROBLEM_CONTENT_TYPE,
        headers=headers,
    )


def _http_exception_handler(request: Request, exc: Exception) -> Response:
    if not isinstance(exc, StarletteHTTPException):  # pragma: no cover - guaranteed by registration
        raise TypeError(type(exc).__name__)
    detail: str | None = exc.detail if isinstance(exc.detail, str) else None
    # Starlette uses the status phrase as the default detail; omit the duplicate.
    if detail == HTTPStatus(exc.status_code).phrase:
        detail = None
    problem = build_problem(exc.status_code, scope=request.scope, detail=detail)
    return problem_response(problem, headers=dict(exc.headers) if exc.headers else None)


def _validation_exception_handler(request: Request, exc: Exception) -> Response:
    if not isinstance(exc, RequestValidationError):  # pragma: no cover - guaranteed by registration
        raise TypeError(type(exc).__name__)
    # Deliberately omit the submitted input to avoid reflecting secrets back to clients.
    issues = [
        ValidationIssue(
            loc=[part for part in err.get("loc", ()) if isinstance(part, str | int)],
            msg=str(err.get("msg", "Invalid value")),
            type=str(err.get("type", "value_error")),
        )
        for err in exc.errors()
    ]
    problem = build_problem(
        422,
        scope=request.scope,
        title="Request validation failed",
        detail="One or more fields are invalid.",
        errors=issues,
    )
    return problem_response(problem)


def _nimbora_error_handler(request: Request, exc: Exception) -> Response:
    if not isinstance(exc, NimboraError):  # pragma: no cover - guaranteed by registration
        raise TypeError(type(exc).__name__)
    problem = build_problem(
        exc.status_code, scope=request.scope, code=exc.code, title=exc.title, detail=exc.detail
    )
    return problem_response(problem, headers=exc.headers)


def register_exception_handlers(app: FastAPI) -> None:
    app.add_exception_handler(StarletteHTTPException, _http_exception_handler)
    app.add_exception_handler(RequestValidationError, _validation_exception_handler)
    app.add_exception_handler(NimboraError, _nimbora_error_handler)
