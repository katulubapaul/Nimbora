"""HTTP behavior: problem details, request IDs, security headers, host and body limits."""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import pytest
from fastapi import FastAPI
from pydantic import BaseModel

from nimbora.core.errors import NimboraError
from nimbora.main import create_app
from tests.conftest import SettingsFactory, client_for

PROBLEM = "application/problem+json"


class QuotaExceededError(NimboraError):
    status_code = 409
    code = "conflict"
    title = "Quota exceeded"


class Payload(BaseModel):
    name: str
    count: int


def app_with_test_routes(app: FastAPI) -> FastAPI:
    @app.post("/__test/echo")
    async def echo(payload: Payload) -> Payload:
        return payload

    @app.get("/__test/crash")
    async def crash() -> None:
        raise RuntimeError("internal detail: db password is hunter2")

    @app.get("/__test/domain-error")
    async def domain_error() -> None:
        raise QuotaExceededError("Project limit reached.")

    return app


@pytest.fixture
async def test_client(make_settings: SettingsFactory) -> AsyncIterator[httpx.AsyncClient]:
    app = app_with_test_routes(create_app(make_settings(max_request_body_bytes=2048)))
    async with client_for(app) as c:
        yield c


async def test_healthz(client: httpx.AsyncClient) -> None:
    response = await client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_system_info(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/v1/system/info")
    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "nimbora"
    assert body["api_version"] == "v1"
    assert body["version"]


async def test_request_id_generated_when_absent(client: httpx.AsyncClient) -> None:
    response = await client.get("/healthz")
    request_id = response.headers["x-request-id"]
    assert len(request_id) == 32


async def test_valid_inbound_request_id_is_reused(client: httpx.AsyncClient) -> None:
    response = await client.get("/healthz", headers={"X-Request-ID": "abc.DEF_123-x"})
    assert response.headers["x-request-id"] == "abc.DEF_123-x"


@pytest.mark.parametrize("bad", ["has space", "a" * 129, "inject\u2028line", "semi;colon"])
async def test_invalid_inbound_request_id_is_replaced(client: httpx.AsyncClient, bad: str) -> None:
    response = await client.get("/healthz", headers={"X-Request-ID": bad.encode("utf-8")})
    assert response.headers["x-request-id"] != bad
    assert len(response.headers["x-request-id"]) == 32


async def test_security_headers_on_success_and_error(client: httpx.AsyncClient) -> None:
    for path in ("/healthz", "/does-not-exist"):
        headers = (await client.get(path)).headers
        assert headers["x-content-type-options"] == "nosniff"
        assert headers["x-frame-options"] == "DENY"
        assert headers["referrer-policy"] == "no-referrer"
        assert "frame-ancestors 'none'" in headers["content-security-policy"]
        assert headers["cache-control"] == "no-store"
        assert "strict-transport-security" not in headers


async def test_hsts_only_in_production(make_settings: SettingsFactory) -> None:
    settings = make_settings(environment="production", secret_key="s" * 40)
    async with client_for(create_app(settings)) as c:
        response = await c.get("/healthz")
    assert response.headers["strict-transport-security"].startswith("max-age=")


async def test_not_found_is_problem_json(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/v1/nope")
    assert response.status_code == 404
    assert response.headers["content-type"] == PROBLEM
    body = response.json()
    assert body["type"] == "urn:nimbora:problem:not-found"
    assert body["title"] == "Not Found"
    assert body["status"] == 404
    assert body["instance"] == "/api/v1/nope"
    assert body["request_id"] == response.headers["x-request-id"]


async def test_method_not_allowed_is_problem_json(client: httpx.AsyncClient) -> None:
    response = await client.post("/healthz")
    assert response.status_code == 405
    assert response.headers["content-type"] == PROBLEM
    assert response.json()["type"] == "urn:nimbora:problem:method-not-allowed"


async def test_validation_error_does_not_echo_input(test_client: httpx.AsyncClient) -> None:
    response = await test_client.post(
        "/__test/echo", json={"name": "ok", "count": "secret-value-xyz"}
    )
    assert response.status_code == 422
    assert response.headers["content-type"] == PROBLEM
    body = response.json()
    assert body["type"] == "urn:nimbora:problem:validation-error"
    assert body["errors"][0]["loc"] == ["body", "count"]
    assert "secret-value-xyz" not in response.text


async def test_unhandled_exception_is_generic_500(test_client: httpx.AsyncClient) -> None:
    response = await test_client.get("/__test/crash")
    assert response.status_code == 500
    assert response.headers["content-type"] == PROBLEM
    assert response.headers["x-content-type-options"] == "nosniff"
    body = response.json()
    assert body["type"] == "urn:nimbora:problem:internal-error"
    assert body["request_id"] == response.headers["x-request-id"]
    assert "hunter2" not in response.text
    assert "RuntimeError" not in response.text


async def test_untrusted_host_is_rejected(client: httpx.AsyncClient) -> None:
    response = await client.get("/healthz", headers={"Host": "evil.example.com"})
    assert response.status_code == 400
    assert response.headers["content-type"] == PROBLEM
    assert response.json()["detail"] == "Invalid host header."


async def test_wildcard_subdomain_hosts(make_settings: SettingsFactory) -> None:
    app = create_app(make_settings(trusted_hosts=["test", "*.nimbora.example"]))
    async with client_for(app) as c:
        ok = await c.get("/healthz", headers={"Host": "eu.nimbora.example:8443"})
        bad = await c.get("/healthz", headers={"Host": "nimbora.example.evil.com"})
        apex = await c.get("/healthz", headers={"Host": "nimbora.example"})
    assert ok.status_code == 200
    assert bad.status_code == 400
    assert apex.status_code == 400


async def test_oversized_body_by_content_length(test_client: httpx.AsyncClient) -> None:
    response = await test_client.post(
        "/__test/echo",
        content=b"x" * 4096,
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 413
    assert response.headers["content-type"] == PROBLEM


async def test_oversized_streamed_body(test_client: httpx.AsyncClient) -> None:
    async def chunks() -> AsyncIterator[bytes]:
        for _ in range(8):
            yield b"x" * 512

    response = await test_client.post(
        "/__test/echo", content=chunks(), headers={"content-type": "application/json"}
    )
    assert response.status_code == 413


async def test_invalid_content_length(test_client: httpx.AsyncClient) -> None:
    response = await test_client.post(
        "/__test/echo",
        content=b"{}",
        headers={"content-type": "application/json", "content-length": "abc"},
    )
    assert response.status_code == 400


async def test_body_within_limit_is_accepted(test_client: httpx.AsyncClient) -> None:
    response = await test_client.post("/__test/echo", json={"name": "a", "count": 1})
    assert response.status_code == 200
    assert response.json() == {"name": "a", "count": 1}


async def test_cors_disabled_by_default(client: httpx.AsyncClient) -> None:
    response = await client.get("/healthz", headers={"Origin": "https://app.example.com"})
    assert "access-control-allow-origin" not in response.headers


async def test_cors_allows_only_configured_origins(make_settings: SettingsFactory) -> None:
    app = create_app(make_settings(cors_origins=["https://app.example.com"]))
    preflight = {"Access-Control-Request-Method": "POST"}
    async with client_for(app) as c:
        allowed = await c.options(
            "/healthz", headers={"Origin": "https://app.example.com", **preflight}
        )
        denied = await c.options(
            "/healthz", headers={"Origin": "https://evil.example.com", **preflight}
        )
    assert allowed.headers["access-control-allow-origin"] == "https://app.example.com"
    assert "access-control-allow-origin" not in denied.headers


async def test_openapi_exposed_in_development(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/v1/openapi.json")
    assert response.status_code == 200
    paths = response.json()["paths"]
    assert {"/healthz", "/readyz", "/api/v1/system/info"} <= set(paths)


async def test_openapi_hidden_in_production(make_settings: SettingsFactory) -> None:
    settings = make_settings(environment="production", secret_key="s" * 40)
    async with client_for(create_app(settings)) as c:
        assert (await c.get("/api/v1/openapi.json")).status_code == 404
        assert (await c.get("/api/v1/docs")).status_code == 404


async def test_readyz_reports_unavailable_dependencies(client: httpx.AsyncClient) -> None:
    # Unit-test settings point at closed ports, so both checks must fail cleanly.
    response = await client.get("/readyz")
    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "degraded"
    assert body["checks"]["database"]["status"] == "error"
    assert body["checks"]["redis"]["status"] == "error"
    assert "127.0.0.1" not in response.text


async def test_domain_errors_map_to_problem_details(test_client: httpx.AsyncClient) -> None:
    response = await test_client.get("/__test/domain-error")
    assert response.status_code == 409
    assert response.headers["content-type"] == PROBLEM
    body = response.json()
    assert body["type"] == "urn:nimbora:problem:conflict"
    assert body["title"] == "Quota exceeded"
    assert body["detail"] == "Project limit reached."
