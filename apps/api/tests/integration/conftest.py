"""Integration tests run against real Postgres and Redis.

Set ``NIMBORA_TEST_DATABASE_URL`` (a superuser or database owner) and ``NIMBORA_TEST_REDIS_URL``.
CI always sets both; locally the tests are skipped with an explicit reason when they are missing.

The suite creates a throwaway database, migrates it as the owner, and connects the API as a
separate ``NOSUPERUSER NOBYPASSRLS`` role, so row-level security is genuinely in effect.
"""

from __future__ import annotations

import asyncio
import os
import sys
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import asyncpg
import httpx
import pytest
from redis.asyncio import Redis
from sqlalchemy.engine import make_url
from temporalio.testing import WorkflowEnvironment

from nimbora.main import create_app
from tests.conftest import SettingsFactory, client_for

DATABASE_URL = os.environ.get("NIMBORA_TEST_DATABASE_URL")
REDIS_URL = os.environ.get("NIMBORA_TEST_REDIS_URL")
API_ROOT = Path(__file__).resolve().parents[2]
APP_ROLE = "nimbora_it_app"
APP_PASSWORD = "nimbora_it_app"  # test-only role in a throwaway database

TABLES = (
    "org_ai_endpoints, ai_proposals, ai_turns, ai_conversations, ai_explanations, cost_entries, cost_syncs, image_scans, alert_events, alert_rules, notification_channels, domains, certificates, environment_variables, org_data_keys, infra_plans, infra_stacks, cloud_connections, environment_runtime, deployments, releases, builds, app_detections, source_snapshots, project_sources, webhook_deliveries, github_installations, "
    "audit_events, environments, projects, api_tokens, invitations, memberships, "
    "organizations, sessions, user_identities, users"
)
TEMPORAL_CLI = os.environ.get("NIMBORA_TEST_TEMPORAL_CLI")  # optional pre-downloaded dev server
DEFAULT_PASSWORD = "correct horse battery staple"


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    if DATABASE_URL and REDIS_URL:
        return
    skip = pytest.mark.skip(
        reason="set NIMBORA_TEST_DATABASE_URL and NIMBORA_TEST_REDIS_URL to run integration tests"
    )
    for item in items:
        if "integration" in item.keywords:
            item.add_marker(skip)


def asyncpg_dsn(url: str) -> str:
    return url.replace("postgresql+asyncpg://", "postgresql://", 1)


async def run_alembic(*args: str, env: dict[str, str]) -> None:
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "alembic", *args,
        cwd=API_ROOT, env={**os.environ, **env},
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )  # fmt: skip
    _, stderr = await asyncio.wait_for(proc.communicate(), timeout=120)
    assert proc.returncode == 0, stderr.decode()


@dataclass(frozen=True)
class Databases:
    owner_url: str  # migrations and test assertions (bypasses RLS)
    app_url: str  # what the API uses (subject to RLS)


@pytest.fixture
def database_url() -> str:
    assert DATABASE_URL
    return DATABASE_URL


@pytest.fixture
def redis_url() -> str:
    assert REDIS_URL
    return REDIS_URL


@pytest.fixture(scope="session")
async def databases() -> AsyncIterator[Databases]:
    assert DATABASE_URL
    base = make_url(DATABASE_URL)
    name = f"nimbora_it_{uuid.uuid4().hex[:10]}"
    admin = await asyncpg.connect(asyncpg_dsn(DATABASE_URL))
    try:
        exists = await admin.fetchval("SELECT 1 FROM pg_roles WHERE rolname = $1", APP_ROLE)
        if not exists:
            await admin.execute(
                f"CREATE ROLE {APP_ROLE} LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD '{APP_PASSWORD}'"
            )
        await admin.execute(f'CREATE DATABASE "{name}"')
        owner_url = base.set(database=name).render_as_string(hide_password=False)
        app_url = base.set(
            database=name, username=APP_ROLE, password=APP_PASSWORD
        ).render_as_string(hide_password=False)
        await run_alembic(
            "upgrade", "head",
            env={"NIMBORA_DATABASE_URL": owner_url, "NIMBORA_DATABASE_APP_ROLE": APP_ROLE},
        )  # fmt: skip
        yield Databases(owner_url=owner_url, app_url=app_url)
    finally:
        await admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        await admin.close()


@pytest.fixture(scope="session")
async def temporal_env() -> AsyncIterator[WorkflowEnvironment]:
    """A real Temporal dev server (downloaded automatically unless NIMBORA_TEST_TEMPORAL_CLI is set)."""
    env = await WorkflowEnvironment.start_local(
        dev_server_existing_path=TEMPORAL_CLI,
        dev_server_extra_args=["--log-level", "error"],
    )
    try:
        yield env
    finally:
        await env.shutdown()


@pytest.fixture
async def owner_db(databases: Databases) -> AsyncIterator[asyncpg.Connection]:
    """Superuser/owner connection for arranging state and asserting on stored data."""
    conn = await asyncpg.connect(asyncpg_dsn(databases.owner_url))
    try:
        yield conn
    finally:
        await conn.close()


@pytest.fixture
async def clean_state(databases: Databases, redis_url: str) -> None:
    conn = await asyncpg.connect(asyncpg_dsn(databases.owner_url))
    try:
        await conn.execute(f"TRUNCATE {TABLES} CASCADE")
    finally:
        await conn.close()
    redis = Redis.from_url(redis_url)
    try:
        await redis.flushdb()
    finally:
        await redis.aclose()


@pytest.fixture
async def api(
    make_settings: SettingsFactory, databases: Databases, redis_url: str, clean_state: None
) -> AsyncIterator[Api]:
    app = create_app(make_settings(database_url=databases.app_url, redis_url=redis_url))
    async with client_for(app) as client:
        yield Api(client)


class Api:
    """Small helper around the HTTP client for readable tests."""

    def __init__(self, client: httpx.AsyncClient) -> None:
        self.client = client

    async def request(
        self, method: str, path: str, token: str | None = None, **kwargs: Any
    ) -> httpx.Response:
        headers = dict(kwargs.pop("headers", {}))
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return await self.client.request(method, f"/api/v1{path}", headers=headers, **kwargs)

    async def get(self, path: str, token: str | None = None, **kw: Any) -> httpx.Response:
        return await self.request("GET", path, token, **kw)

    async def post(self, path: str, token: str | None = None, **kw: Any) -> httpx.Response:
        return await self.request("POST", path, token, **kw)

    async def patch(self, path: str, token: str | None = None, **kw: Any) -> httpx.Response:
        return await self.request("PATCH", path, token, **kw)

    async def delete(self, path: str, token: str | None = None, **kw: Any) -> httpx.Response:
        return await self.request("DELETE", path, token, **kw)

    async def signup(
        self,
        email: str,
        password: str = DEFAULT_PASSWORD,
        display_name: str | None = None,
        invitation_token: str | None = None,
    ) -> str:
        body: dict[str, Any] = {
            "email": email,
            "password": password,
            "display_name": display_name or email.split("@")[0],
        }
        if invitation_token:
            body["invitation_token"] = invitation_token
        response = await self.post("/auth/signup", json=body)
        assert response.status_code == 201, response.text
        token: str = response.json()["token"]
        return token

    async def me(self, token: str) -> dict[str, Any]:
        response = await self.get("/me", token)
        assert response.status_code == 200, response.text
        data: dict[str, Any] = response.json()
        return data

    async def create_org(self, token: str, slug: str, name: str | None = None) -> dict[str, Any]:
        response = await self.post("/orgs", token, json={"slug": slug, "name": name or slug})
        assert response.status_code == 201, response.text
        data: dict[str, Any] = response.json()
        return data

    async def add_member(self, owner_token: str, org: str, email: str, role: str) -> str:
        """Invite ``email`` with ``role``, sign them up through the invitation; return token."""
        response = await self.post(
            f"/orgs/{org}/invitations", owner_token, json={"email": email, "role": role}
        )
        assert response.status_code == 201, response.text
        return await self.signup(email, invitation_token=response.json()["token"])


TokenFactory = Callable[..., Awaitable[str]]
