from __future__ import annotations

import hashlib

import asyncpg
import pytest

from nimbora.main import create_app
from tests.conftest import UNREACHABLE_REDIS, SettingsFactory, client_for
from tests.integration.conftest import DEFAULT_PASSWORD, Api, Databases

pytestmark = pytest.mark.integration


async def test_signup_returns_session_and_normalizes_email(api: Api) -> None:
    response = await api.post(
        "/auth/signup",
        json={"email": "Alice@Example.COM", "password": DEFAULT_PASSWORD, "display_name": "Alice"},
    )
    assert response.status_code == 201
    body = response.json()
    assert body["token"].startswith("nbs_")
    assert body["user"]["email"] == "alice@example.com"
    assert body["user"]["ui_mode"] == "simple"
    me = await api.me(body["token"])
    assert me["display_name"] == "Alice"


async def test_tokens_and_passwords_are_never_stored_in_plaintext(
    api: Api, owner_db: asyncpg.Connection
) -> None:
    token = await api.signup("alice@example.com")
    row = await owner_db.fetchrow("SELECT password_hash FROM users")
    assert row is not None
    assert row["password_hash"].startswith("$argon2id$")
    assert DEFAULT_PASSWORD not in row["password_hash"]
    stored = await owner_db.fetchval("SELECT token_hash FROM sessions")
    assert stored == hashlib.sha256(token.encode()).digest()


@pytest.mark.parametrize(
    ("password", "fragment"),
    [
        ("short", "at least 12"),
        ("x" * 129, "at most 128"),
        ("bob@example.com", "same as the email"),
    ],
)
async def test_password_policy(api: Api, password: str, fragment: str) -> None:
    response = await api.post(
        "/auth/signup",
        json={"email": "bob@example.com", "password": password, "display_name": "Bob"},
    )
    assert response.status_code == 422
    assert fragment in response.json()["detail"]
    assert password not in response.text


async def test_duplicate_email_conflicts(api: Api) -> None:
    await api.signup("alice@example.com")
    response = await api.post(
        "/auth/signup",
        json={"email": "ALICE@example.com", "password": DEFAULT_PASSWORD, "display_name": "A"},
    )
    assert response.status_code == 409


async def test_login_success_and_uniform_failures(api: Api, owner_db: asyncpg.Connection) -> None:
    await api.signup("alice@example.com")
    ok = await api.post(
        "/auth/login", json={"email": "ALICE@example.com", "password": DEFAULT_PASSWORD}
    )
    assert ok.status_code == 200
    assert ok.json()["token"].startswith("nbs_")

    wrong = await api.post(
        "/auth/login", json={"email": "alice@example.com", "password": "wrong password!!"}
    )
    unknown = await api.post(
        "/auth/login", json={"email": "nobody@example.com", "password": "wrong password!!"}
    )
    await owner_db.execute("UPDATE users SET is_disabled = true")
    disabled = await api.post(
        "/auth/login", json={"email": "alice@example.com", "password": DEFAULT_PASSWORD}
    )
    for r in (wrong, unknown, disabled):
        assert r.status_code == 401
        assert r.headers["www-authenticate"] == "Bearer"
        assert r.json()["detail"] == "Invalid email or password."

    failed = await owner_db.fetch(
        "SELECT target_id, metadata::text AS md FROM audit_events "
        "WHERE action = 'auth.login_failed'"
    )
    assert len(failed) == 3
    assert all("wrong password" not in r["md"] for r in failed)


async def test_disabled_user_session_stops_working(api: Api, owner_db: asyncpg.Connection) -> None:
    token = await api.signup("alice@example.com")
    await owner_db.execute("UPDATE users SET is_disabled = true")
    assert (await api.get("/me", token)).status_code == 401


@pytest.mark.parametrize(
    "header",
    ["", "Bearer", "Basic abc", "Bearer nbs_short", "Bearer nbs_" + "A" * 43, "Bearer " + "x" * 47],
)
async def test_invalid_credentials_get_401(api: Api, header: str) -> None:
    headers = {"Authorization": header} if header else {}
    response = await api.get("/me", headers=headers)
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert response.headers["content-type"] == "application/problem+json"


async def test_logout_revokes_the_session(api: Api) -> None:
    token = await api.signup("alice@example.com")
    assert (await api.post("/auth/logout", token)).status_code == 204
    assert (await api.get("/me", token)).status_code == 401


async def test_expired_and_idle_sessions_are_rejected(
    api: Api, owner_db: asyncpg.Connection
) -> None:
    expired = await api.signup("alice@example.com")
    await owner_db.execute("UPDATE sessions SET expires_at = now() - interval '1 second'")
    assert (await api.get("/me", expired)).status_code == 401

    idle = await api.signup("bob@example.com")
    await owner_db.execute(
        "UPDATE sessions SET last_seen_at = now() - interval '8 days' "
        "WHERE user_id = (SELECT id FROM users WHERE email = 'bob@example.com')"
    )
    assert (await api.get("/me", idle)).status_code == 401


async def test_profile_update(api: Api) -> None:
    token = await api.signup("alice@example.com")
    response = await api.patch(
        "/me", token, json={"display_name": "  Alice B  ", "ui_mode": "advanced"}
    )
    assert response.status_code == 200
    assert response.json()["display_name"] == "Alice B"
    assert response.json()["ui_mode"] == "advanced"
    bad = await api.patch("/me", token, json={"ui_mode": "expert"})
    assert bad.status_code == 422
    extra = await api.patch("/me", token, json={"email": "evil@example.com"})
    assert extra.status_code == 422


async def test_password_change_revokes_other_sessions(api: Api) -> None:
    first = await api.signup("alice@example.com")
    second = (
        await api.post(
            "/auth/login", json={"email": "alice@example.com", "password": DEFAULT_PASSWORD}
        )
    ).json()["token"]

    wrong = await api.post(
        "/me/password", first,
        json={"current_password": "not my password", "new_password": "a brand new passphrase"},
    )  # fmt: skip
    assert wrong.status_code == 401

    ok = await api.post(
        "/me/password", first,
        json={"current_password": DEFAULT_PASSWORD, "new_password": "a brand new passphrase"},
    )  # fmt: skip
    assert ok.status_code == 204
    assert (await api.get("/me", first)).status_code == 200
    assert (await api.get("/me", second)).status_code == 401
    old = await api.post(
        "/auth/login", json={"email": "alice@example.com", "password": DEFAULT_PASSWORD}
    )
    assert old.status_code == 401
    new = await api.post(
        "/auth/login", json={"email": "alice@example.com", "password": "a brand new passphrase"}
    )
    assert new.status_code == 200


async def test_login_rate_limit_per_email(api: Api) -> None:
    await api.signup("alice@example.com")
    body = {"email": "alice@example.com", "password": "wrong password!!"}
    statuses = [(await api.post("/auth/login", json=body)).status_code for _ in range(11)]
    assert statuses[:10] == [401] * 10
    assert statuses[10] == 429
    limited = await api.post("/auth/login", json=body)
    assert int(limited.headers["retry-after"]) > 0
    assert limited.json()["type"] == "urn:nimbora:problem:rate-limited"


async def test_signup_rate_limit_per_ip(api: Api) -> None:
    for i in range(10):
        await api.signup(f"user{i}@example.com")
    response = await api.post(
        "/auth/signup",
        json={"email": "one-more@example.com", "password": DEFAULT_PASSWORD, "display_name": "x"},
    )
    assert response.status_code == 429


async def test_auth_fails_closed_when_redis_is_down(
    make_settings: SettingsFactory, databases: Databases, clean_state: None
) -> None:
    app = create_app(make_settings(database_url=databases.app_url, redis_url=UNREACHABLE_REDIS))
    async with client_for(app) as client:
        response = await client.post(
            "/api/v1/auth/login", json={"email": "a@example.com", "password": DEFAULT_PASSWORD}
        )
    assert response.status_code == 503


async def test_signup_disabled_allows_only_bootstrap_and_invitations(
    make_settings: SettingsFactory, databases: Databases, redis_url: str, clean_state: None
) -> None:
    settings = make_settings(
        database_url=databases.app_url, redis_url=redis_url, signup_enabled=False
    )
    async with client_for(create_app(settings)) as client:
        api = Api(client)
        first = await api.signup("founder@example.com")  # bootstrap user is allowed
        refused = await api.post(
            "/auth/signup",
            json={
                "email": "stranger@example.com",
                "password": DEFAULT_PASSWORD,
                "display_name": "S",
            },
        )
        assert refused.status_code == 403

        await api.create_org(first, "acme")
        invited = await api.add_member(first, "acme", "invitee@example.com", "developer")
        orgs = (await api.get("/orgs", invited)).json()
        assert [(o["slug"], o["role"]) for o in orgs] == [("acme", "developer")]
