"""Pure ASGI middleware: request context, trusted hosts, body limits, security headers.

Order in the app (outermost first): SecurityHeaders → RequestContext → TrustedHost →
BodySizeLimit → CORS → router.
"""

from __future__ import annotations

import re
import time
import uuid
from collections.abc import Iterable

import structlog
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from nimbora.core.errors import build_problem, problem_body
from nimbora.core.logging import get_logger

REQUEST_ID_HEADER = "x-request-id"
_REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,128}$")

_access_log = get_logger("nimbora.access")
_error_log = get_logger("nimbora.error")


def is_valid_request_id(value: str) -> bool:
    return bool(_REQUEST_ID_PATTERN.fullmatch(value))


def _ensure_state(scope: Scope) -> dict[str, object]:
    state: dict[str, object] = scope.setdefault("state", {})
    return state


async def _send_problem(scope: Scope, send: Send, status: int, detail: str | None = None) -> None:
    body = problem_body(build_problem(status, scope=scope, detail=detail))
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/problem+json"),
                (b"content-length", str(len(body)).encode()),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


class RequestContextMiddleware:
    """Assigns a request ID, writes one access log line, and converts crashes into 500s."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        inbound = Headers(scope=scope).get(REQUEST_ID_HEADER)
        request_id = inbound if inbound and is_valid_request_id(inbound) else uuid.uuid4().hex
        _ensure_state(scope)["request_id"] = request_id

        status_code = 500
        response_started = False

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code, response_started
            if message["type"] == "http.response.start":
                response_started = True
                status_code = message["status"]
                MutableHeaders(scope=message).append(REQUEST_ID_HEADER, request_id)
            await send(message)

        start = time.perf_counter()
        with structlog.contextvars.bound_contextvars(request_id=request_id):
            try:
                await self.app(scope, receive, send_wrapper)
            except Exception:
                _error_log.exception("unhandled_exception", path=scope.get("path"))
                if response_started:
                    raise
                await _send_problem(scope, send_wrapper, 500)
            finally:
                _access_log.info(
                    "request",
                    method=scope.get("method"),
                    path=scope.get("path"),
                    status=status_code,
                    duration_ms=round((time.perf_counter() - start) * 1000, 2),
                )


class TrustedHostMiddleware:
    """Rejects requests whose Host header is not allowed. Supports ``*.example.com`` patterns."""

    def __init__(self, app: ASGIApp, allowed_hosts: Iterable[str]) -> None:
        self.app = app
        hosts = [h.lower() for h in allowed_hosts]
        self.allow_any = "*" in hosts
        self.exact = {h for h in hosts if not h.startswith("*.")}
        self.suffixes = tuple(h[1:] for h in hosts if h.startswith("*."))

    def is_allowed(self, host: str) -> bool:
        if self.allow_any:
            return True
        if host in self.exact:
            return True
        return bool(self.suffixes) and host.endswith(self.suffixes)

    @staticmethod
    def _hostname(header: str) -> str:
        header = header.strip().lower()
        if header.startswith("["):  # IPv6 literal, e.g. [::1]:8000
            return header.split("]", 1)[0] + "]"
        return header.split(":", 1)[0]

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        host = self._hostname(Headers(scope=scope).get("host", ""))
        if host and self.is_allowed(host):
            await self.app(scope, receive, send)
            return
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        await _send_problem(scope, send, 400, detail="Invalid host header.")


class _BodyTooLargeError(Exception):
    pass


class BodySizeLimitMiddleware:
    """Rejects request bodies larger than ``max_bytes`` with 413, without buffering them."""

    def __init__(
        self,
        app: ASGIApp,
        max_bytes: int,
        overrides: Iterable[tuple[str, int]] = (),
    ) -> None:
        self.app = app
        self.max_bytes = max_bytes
        # (path regex, limit) pairs for routes that legitimately take larger bodies.
        self.overrides = [(re.compile(pattern), limit) for pattern, limit in overrides]

    def limit_for(self, path: str) -> int:
        for pattern, limit in self.overrides:
            if pattern.match(path):
                return limit
        return self.max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        max_bytes = self.limit_for(scope.get("path", ""))

        content_length = Headers(scope=scope).get("content-length")
        if content_length is not None:
            try:
                declared = int(content_length)
            except ValueError:
                await _send_problem(scope, send, 400, detail="Invalid Content-Length header.")
                return
            if declared > max_bytes:
                await _send_problem(scope, send, 413, detail=self._detail(max_bytes))
                return

        received = 0
        response_started = False
        rejected = False

        async def limited_receive() -> Message:
            nonlocal received, rejected
            message = await receive()
            if message["type"] == "http.request" and not rejected:
                received += len(message.get("body", b""))
                if received > max_bytes:
                    rejected = True
                    if not response_started:
                        await _send_problem(scope, send, 413, detail=self._detail(max_bytes))
                    # Frameworks may catch this and try to respond; tracking_send drops that.
                    raise _BodyTooLargeError
            return message

        async def tracking_send(message: Message) -> None:
            nonlocal response_started
            if rejected:
                return
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, tracking_send)
        except _BodyTooLargeError:
            if response_started:
                raise

    @staticmethod
    def _detail(max_bytes: int) -> str:
        return f"Request body exceeds the {max_bytes}-byte limit."


_BASE_SECURITY_HEADERS: tuple[tuple[str, str], ...] = (
    ("x-content-type-options", "nosniff"),
    ("x-frame-options", "DENY"),
    ("referrer-policy", "no-referrer"),
    ("cross-origin-opener-policy", "same-origin"),
    ("cross-origin-resource-policy", "same-origin"),
    ("permissions-policy", "camera=(), microphone=(), geolocation=(), payment=()"),
)
_API_CSP = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
_HSTS = "max-age=63072000; includeSubDomains"


class SecurityHeadersMiddleware:
    """Adds security headers to every HTTP response.

    Interactive docs pages load Swagger/ReDoc assets from a CDN, so they get no CSP; those pages
    are disabled in production unless explicitly enabled.
    """

    def __init__(self, app: ASGIApp, *, hsts: bool, csp_exempt_paths: Iterable[str] = ()) -> None:
        self.app = app
        self.hsts = hsts
        self.csp_exempt_paths = frozenset(csp_exempt_paths)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in _BASE_SECURITY_HEADERS:
                    headers.setdefault(name, value)
                if path not in self.csp_exempt_paths:
                    headers.setdefault("content-security-policy", _API_CSP)
                headers.setdefault("cache-control", "no-store")
                if self.hsts:
                    headers.setdefault("strict-transport-security", _HSTS)
            await send(message)

        await self.app(scope, receive, send_wrapper)
