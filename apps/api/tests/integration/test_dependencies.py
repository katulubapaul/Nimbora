from __future__ import annotations

import asyncio
import os
import sys
import uuid
from pathlib import Path

import asyncpg
import pytest

from nimbora.main import create_app
from tests.conftest import UNREACHABLE_REDIS, SettingsFactory, client_for

pytestmark = pytest.mark.integration

API_ROOT = Path(__file__).resolve().parents[2]


async def test_readyz_ok_with_real_services(
    make_settings: SettingsFactory, database_url: str, redis_url: str
) -> None:
    app = create_app(make_settings(database_url=database_url, redis_url=redis_url))
    async with client_for(app) as client:
        response = await client.get("/readyz")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "ok"
    assert body["checks"]["database"]["status"] == "ok"
    assert body["checks"]["redis"]["status"] == "ok"


async def test_readyz_degraded_when_redis_down(
    make_settings: SettingsFactory, database_url: str
) -> None:
    app = create_app(make_settings(database_url=database_url, redis_url=UNREACHABLE_REDIS))
    async with client_for(app) as client:
        response = await client.get("/readyz")
    assert response.status_code == 503
    checks = response.json()["checks"]
    assert checks["database"]["status"] == "ok"
    assert checks["redis"]["status"] == "error"


def _asyncpg_dsn(url: str) -> str:
    return url.replace("postgresql+asyncpg://", "postgresql://", 1)


async def test_alembic_upgrade_head_on_empty_database(database_url: str) -> None:
    """Create a throwaway database, run migrations against it, then drop it."""
    base, _, _ = database_url.rpartition("/")
    name = f"nimbora_migrate_{uuid.uuid4().hex[:12]}"
    admin = await asyncpg.connect(_asyncpg_dsn(database_url))
    try:
        await admin.execute(f'CREATE DATABASE "{name}"')
        env = {**os.environ, "NIMBORA_DATABASE_URL": f"{base}/{name}"}
        for args in (["upgrade", "head"], ["check"], ["current"], ["downgrade", "base"]):
            proc = await asyncio.create_subprocess_exec(
                sys.executable,
                "-m",
                "alembic",
                *args,
                cwd=API_ROOT,
                env=env,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            _, stderr = await asyncio.wait_for(proc.communicate(), timeout=60)
            assert proc.returncode == 0, stderr.decode()
    finally:
        await admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        await admin.close()
