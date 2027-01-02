"""Operator commands (python -m nimbora.admin) against the real database as the app role."""

from __future__ import annotations

import io
import uuid

import asyncpg
import pytest

from nimbora import admin
from tests.conftest import SettingsFactory
from tests.integration.conftest import Api, Databases
from tests.integration.test_tokens import make_token

pytestmark = pytest.mark.integration
NEW = "a brand new passphrase 42"


class Piped(io.StringIO):
    def isatty(self) -> bool:
        return False


async def test_reset_password(
    api: Api, databases: Databases, make_settings: SettingsFactory, owner_db: asyncpg.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    session = await api.signup("alice@example.com")
    await api.create_org(session, "acme")
    token = await make_token(api, session, "acme", ["org:read"])
    settings = make_settings(database_url=databases.app_url)
    monkeypatch.setattr(admin, "Settings", lambda: settings)

    # Weak passwords and unknown users are refused; nothing changes.
    assert await admin.run(["reset-password", "alice@example.com"], Piped("short\n")) == 1
    assert await admin.run(["reset-password", "nobody@example.com"], Piped(NEW + "\n")) == 1
    assert (await api.get("/me", session)).status_code == 200

    assert await admin.run(["reset-password", "Alice@Example.com"], Piped(NEW + "\n")) == 0
    assert (await api.get("/me", session)).status_code == 401  # signed out everywhere
    assert (await api.get("/orgs", token)).status_code == 200  # tokens kept by default
    r = await api.post("/auth/login", json={"email": "alice@example.com", "password": NEW})
    assert r.status_code == 200, r.text

    assert (
        await admin.run(
            ["reset-password", "alice@example.com", "--revoke-tokens"], Piped(NEW + "!\n")
        )
        == 0
    )
    assert (await api.get("/orgs", token)).status_code == 401

    rows = await owner_db.fetch(
        "SELECT actor_type, target_id, metadata FROM audit_events "
        "WHERE action = 'user.password_reset' ORDER BY created_at"
    )
    user_id = await owner_db.fetchval("SELECT id FROM users WHERE email = 'alice@example.com'")
    assert [(r["actor_type"], r["target_id"]) for r in rows] == [
        ("system", str(user_id)), ("system", str(user_id)),
    ]  # fmt: skip
    assert '"tokens_revoked": 1' in rows[1]["metadata"]
    assert NEW not in str([dict(r) for r in rows])
    assert isinstance(user_id, uuid.UUID)
