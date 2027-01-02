"""Row-level security, tested directly as the application role (no API in between)."""

from __future__ import annotations

import uuid

import asyncpg
import pytest

from tests.integration.conftest import Api, Databases, asyncpg_dsn

pytestmark = pytest.mark.integration


async def seed(api: Api) -> tuple[uuid.UUID, uuid.UUID]:
    alice = await api.signup("alice@example.com")
    bob = await api.signup("bob@example.com")
    acme = await api.create_org(alice, "acme")
    globex = await api.create_org(bob, "globex")
    await api.post("/orgs/acme/projects", alice, json={"slug": "a", "name": "A"})
    await api.post("/orgs/globex/projects", bob, json={"slug": "g", "name": "G"})
    return uuid.UUID(acme["id"]), uuid.UUID(globex["id"])


@pytest.fixture
async def app_conn(databases: Databases) -> asyncpg.Connection:
    conn = await asyncpg.connect(asyncpg_dsn(databases.app_url))
    yield conn
    await conn.close()


async def test_app_role_is_not_privileged(app_conn: asyncpg.Connection, api: Api) -> None:
    row = await app_conn.fetchrow(
        "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user"
    )
    assert row is not None
    assert row["rolsuper"] is False
    assert row["rolbypassrls"] is False


async def test_no_tenant_setting_means_no_rows(app_conn: asyncpg.Connection, api: Api) -> None:
    await seed(api)
    assert await app_conn.fetchval("SELECT count(*) FROM projects") == 0
    assert await app_conn.fetchval("SELECT count(*) FROM audit_events") == 0


async def test_tenant_setting_limits_rows_to_one_org(
    app_conn: asyncpg.Connection, api: Api
) -> None:
    acme, globex = await seed(api)
    async with app_conn.transaction():
        await app_conn.execute("SELECT set_config('nimbora.org_id', $1, true)", str(acme))
        rows = await app_conn.fetch("SELECT slug, org_id FROM projects")
        assert [(r["slug"], r["org_id"]) for r in rows] == [("a", acme)]
        # Writing into another org is rejected by the policy's WITH CHECK.
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await app_conn.execute(
                "INSERT INTO projects (id, org_id, slug, name) VALUES ($1, $2, 'x', 'X')",
                uuid.uuid4(),
                globex,
            )
    # The setting is transaction-local: it is gone afterwards.
    assert await app_conn.fetchval("SELECT count(*) FROM projects") == 0


async def test_audit_events_are_append_only_for_the_app(
    app_conn: asyncpg.Connection, api: Api
) -> None:
    acme, _ = await seed(api)
    async with app_conn.transaction():
        await app_conn.execute("SELECT set_config('nimbora.org_id', $1, true)", str(acme))
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await app_conn.execute("UPDATE audit_events SET action = 'tampered'")
    async with app_conn.transaction():
        await app_conn.execute("SELECT set_config('nimbora.org_id', $1, true)", str(acme))
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await app_conn.execute("DELETE FROM audit_events")


async def test_environment_cannot_point_at_another_orgs_project(
    owner_db: asyncpg.Connection, api: Api
) -> None:
    acme, _ = await seed(api)
    globex_project = await owner_db.fetchval("SELECT id FROM projects WHERE slug = 'g'")
    with pytest.raises(asyncpg.ForeignKeyViolationError):
        await owner_db.execute(
            "INSERT INTO environments (id, org_id, project_id, name, kind) "
            "VALUES ($1, $2, $3, 'prod', 'production')",
            uuid.uuid4(),
            acme,
            globex_project,
        )


async def test_every_table_with_an_org_id_has_forced_row_level_security(
    app_conn: asyncpg.Connection, api: Api
) -> None:
    rows = await app_conn.fetch(
        "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity FROM pg_class c "
        "JOIN pg_namespace n ON n.oid = c.relnamespace "
        "JOIN pg_attribute a ON a.attrelid = c.oid AND a.attname = 'org_id' AND NOT a.attisdropped "
        "WHERE n.nspname = 'public' AND c.relkind = 'r'"
    )
    # Used before an organization context exists (docs/architecture/data-model.md): they rely
    # on service-layer filters.
    unscoped = {"memberships", "invitations", "api_tokens", "github_installations"}
    missing = sorted(
        r["relname"]
        for r in rows
        if r["relname"] not in unscoped and not (r["relrowsecurity"] and r["relforcerowsecurity"])
    )
    assert {r["relname"] for r in rows} >= {"ai_conversations", "ai_turns", "ai_proposals"}
    assert missing == []
