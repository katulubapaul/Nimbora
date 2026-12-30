from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from nimbora.core.config import Settings
from nimbora.main import create_app

# Ports nothing listens on: unit tests must never depend on real services.
UNREACHABLE_DB = "postgresql+asyncpg://nimbora:nimbora@127.0.0.1:1/nimbora"
UNREACHABLE_REDIS = "redis://127.0.0.1:1/0"

# Shared fixtures for the ECS and database tests (pytest allows plugins only here).
pytest_plugins = ["tests.integration.ecs_fixtures"]

SettingsFactory = Callable[..., Settings]
# A fixed instance key for tests (32 bytes, base64). Tests without one pass secrets_key=None.
TEST_SECRETS_KEY = "bmltYm9yYS10ZXN0LXNlY3JldHMta2V5LTMyLWJ5dGU="


@pytest.fixture
def make_settings() -> SettingsFactory:
    def factory(**overrides: Any) -> Settings:
        values: dict[str, Any] = {
            "environment": "test",
            "trusted_hosts": ["test"],
            "database_url": UNREACHABLE_DB,
            "redis_url": UNREACHABLE_REDIS,
            "readiness_timeout_seconds": 0.5,
            "log_format": "console",
            "secrets_key": TEST_SECRETS_KEY,
        }
        values.update(overrides)
        return Settings(_env_file=None, **values)

    return factory


@asynccontextmanager
async def client_for(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield client


@pytest.fixture
async def client(make_settings: SettingsFactory) -> AsyncIterator[httpx.AsyncClient]:
    async with client_for(create_app(make_settings())) as c:
        yield c
