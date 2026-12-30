"""Phase 5a: environment variables and write-only secrets (API, database, worker decryption)."""

from __future__ import annotations

import base64
import uuid
from collections.abc import AsyncIterator

import asyncpg
import pytest

from nimbora.core.config import Settings
from nimbora.core.deps import set_tenant
from nimbora.core.runtime import Runtime
from nimbora.main import create_app
from nimbora.modules.variables import runtime as variables
from tests.conftest import SettingsFactory, client_for
from tests.integration.conftest import Api, Databases
from tests.integration.test_tokens import make_token

pytestmark = pytest.mark.integration

VARS = "/orgs/acme/projects/web/environments/production/variables"
SECRET = "s3cret-value-that-must-not-leak"


@pytest.fixture
async def v(
    make_settings: SettingsFactory, databases: Databases, redis_url: str, clean_state: None
) -> AsyncIterator[tuple[Api, str, Settings]]:
    settings = make_settings(database_url=databases.app_url, redis_url=redis_url)
    async with client_for(create_app(settings)) as client:
        api = Api(client)
        owner = await api.signup("owner@example.com")
        await api.create_org(owner, "acme")
        await api.post("/orgs/acme/projects", owner, json={"slug": "web", "name": "Web"})
        await api.post(
            "/orgs/acme/projects/web/environments", owner,
            json={"name": "production", "kind": "production"},
        )  # fmt: skip
        yield api, owner, settings


async def put(api: Api, token: str, name: str, value: str, *, secret: bool = False):  # type: ignore[no-untyped-def]
    return await api.request(
        "PUT", f"{VARS}/{name}", token, json={"value": value, "secret": secret}
    )


async def resolve(settings: Settings, org_id: uuid.UUID, env_id: uuid.UUID):  # type: ignore[no-untyped-def]
    runtime = Runtime.create(settings)
    try:
        async with runtime.db.sessionmaker() as db:
            await set_tenant(db, org_id)
            return await variables.resolve(db, settings, org_id, env_id)
    finally:
        await runtime.close()


async def ids(owner_db: asyncpg.Connection) -> tuple[uuid.UUID, uuid.UUID]:
    row = await owner_db.fetchrow("SELECT org_id, id FROM environments WHERE name = 'production'")
    assert row is not None
    return row["org_id"], row["id"]


async def test_plain_and_secret_variables(
    v: tuple[Api, str, Settings], owner_db: asyncpg.Connection
) -> None:
    api, owner, settings = v
    r = await put(api, owner, "DATABASE_URL", "postgres://db/app")
    assert r.status_code == 200, r.text
    assert r.json()["value"] == "postgres://db/app"
    r = await put(api, owner, "API_KEY", SECRET, secret=True)
    assert r.status_code == 200, r.text
    assert r.json() == {**r.json(), "name": "API_KEY", "secret": True, "value": None}

    listed = (await api.get(VARS, owner)).json()
    assert listed["secrets_enabled"] is True
    assert [(x["name"], x["secret"], x["value"]) for x in listed["variables"]] == [
        ("API_KEY", True, None), ("DATABASE_URL", False, "postgres://db/app"),
    ]  # fmt: skip
    assert SECRET not in str(listed)

    # In the database the secret exists only as ciphertext, under a wrapped org data key.
    row = await owner_db.fetchrow(
        "SELECT value, ciphertext FROM environment_variables WHERE name = 'API_KEY'"
    )
    assert row is not None
    assert row["value"] is None
    assert SECRET.encode() not in row["ciphertext"]
    assert await owner_db.fetchval("SELECT count(*) FROM org_data_keys") == 1
    events = await owner_db.fetch("SELECT action, metadata::text AS m FROM audit_events")
    assert {"variable.set"} <= {e["action"] for e in events}
    assert all(SECRET not in e["m"] for e in events)

    # Only the worker side decrypts.
    org_id, env_id = await ids(owner_db)
    got = await resolve(settings, org_id, env_id)
    assert got.plain == {"DATABASE_URL": "postgres://db/app"}
    assert got.secrets == {"API_KEY": SECRET}
    assert SECRET not in repr(got)

    # Replacing turns a secret into a plain variable and back; delete removes it.
    assert (await put(api, owner, "API_KEY", "now-plain")).json()["value"] == "now-plain"
    assert (await put(api, owner, "API_KEY", SECRET, secret=True)).json()["value"] is None
    assert (await api.delete(f"{VARS}/API_KEY", owner)).status_code == 204
    assert (await api.delete(f"{VARS}/API_KEY", owner)).status_code == 404
    assert [x["name"] for x in (await api.get(VARS, owner)).json()["variables"]] == ["DATABASE_URL"]


async def test_ciphertext_moved_to_another_row_or_key_fails_to_decrypt(
    v: tuple[Api, str, Settings], owner_db: asyncpg.Connection, make_settings: SettingsFactory
) -> None:
    api, owner, settings = v
    await put(api, owner, "API_KEY", SECRET, secret=True)
    await put(api, owner, "OTHER", "other-secret", secret=True)
    org_id, env_id = await ids(owner_db)

    other_kek = make_settings(
        database_url=settings.database_url, redis_url=settings.redis_url,
        secrets_key=base64.b64encode(b"k" * 32).decode(),
    )  # fmt: skip
    with pytest.raises(variables.VariablesUnavailableError, match="different NIMBORA_SECRETS_KEY"):
        await resolve(other_kek, org_id, env_id)
    no_kek = make_settings(
        database_url=settings.database_url, redis_url=settings.redis_url, secrets_key=None
    )
    with pytest.raises(variables.VariablesUnavailableError, match="not set on the worker"):
        await resolve(no_kek, org_id, env_id)

    await owner_db.execute(
        "UPDATE environment_variables SET ciphertext = "
        "(SELECT ciphertext FROM environment_variables WHERE name = 'OTHER') WHERE name = 'API_KEY'"
    )
    with pytest.raises(variables.VariablesUnavailableError, match="associated data"):
        await resolve(settings, org_id, env_id)


async def test_names_values_and_limits(v: tuple[Api, str, Settings]) -> None:
    api, owner, _ = v
    for name in ("PORT", "NIMBORA_URL", "AWS_REGION", "ECS_X", "lower", "1X"):
        r = await put(api, owner, name, "x")
        assert r.status_code == 422, (name, r.text)
    big = "v" * (32 * 1024 + 1)
    r = await put(api, owner, "BIG", big, secret=True)
    assert r.status_code == 422
    assert big not in r.text  # validation errors never echo values
    assert (await put(api, owner, "NUL", "a\x00b")).status_code == 422
    # PG* names are fine while no Nimbora database is attached.
    assert (await put(api, owner, "PGHOST", "db.example.com")).status_code == 200

    half = "v" * (32 * 1024)
    assert (await put(api, owner, "A", half)).status_code == 200
    r = await put(api, owner, "B", half)
    assert r.status_code == 409
    assert "64 KiB" in r.json()["detail"]
    assert (await put(api, owner, "A", "small")).status_code == 200  # replacing is not adding
    for i in range(198):
        assert (await put(api, owner, f"V{i}", "x")).status_code == 200
    r = await put(api, owner, "ONE_TOO_MANY", "x")
    assert r.status_code == 409
    assert "200" in r.json()["detail"]
    assert (await put(api, owner, "A", "replace-still-works")).status_code == 200


async def test_permissions_tokens_and_isolation(v: tuple[Api, str, Settings]) -> None:
    api, owner, _ = v
    viewer = await api.add_member(owner, "acme", "viewer@example.com", "viewer")
    dev = await api.add_member(owner, "acme", "dev@example.com", "developer")
    assert (await api.get(VARS, viewer)).status_code == 200
    assert (await put(api, viewer, "A", "1")).status_code == 403
    assert (await api.delete(f"{VARS}/A", viewer)).status_code == 403
    assert (await put(api, dev, "A", "1", secret=True)).status_code == 200

    read_only = await make_token(api, owner, "acme", ["environment:read"])
    writer = await make_token(api, owner, "acme", ["environment:read", "variables:write"])
    assert (await put(api, read_only, "B", "1")).status_code == 403
    assert (await put(api, writer, "B", "1")).status_code == 200

    stranger = await api.signup("stranger@example.com")
    await api.create_org(stranger, "other")
    assert (await api.get(VARS, stranger)).status_code == 404
    assert (await put(api, stranger, "A", "x")).status_code == 404


async def test_without_an_instance_key_secrets_are_refused(
    make_settings: SettingsFactory, databases: Databases, redis_url: str, clean_state: None
) -> None:
    settings = make_settings(database_url=databases.app_url, redis_url=redis_url, secrets_key=None)
    async with client_for(create_app(settings)) as client:
        api = Api(client)
        owner = await api.signup("owner@example.com")
        await api.create_org(owner, "acme")
        await api.post("/orgs/acme/projects", owner, json={"slug": "web", "name": "Web"})
        await api.post(
            "/orgs/acme/projects/web/environments", owner,
            json={"name": "production", "kind": "production"},
        )  # fmt: skip
        r = await put(api, owner, "API_KEY", SECRET, secret=True)
        assert r.status_code == 503
        assert "NIMBORA_SECRETS_KEY" in r.json()["detail"]
        assert (await put(api, owner, "PLAIN", "ok")).status_code == 200
        assert (await api.get(VARS, owner)).json()["secrets_enabled"] is False
