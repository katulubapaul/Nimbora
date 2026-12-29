"""Phase 3d: sign in with GitHub against the simulated GitHub (real Postgres and Redis)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qs, urlsplit

import asyncpg
import httpx
import pytest

from nimbora.main import create_app
from tests.conftest import SettingsFactory, client_for
from tests.helpers import fake_github as gh
from tests.integration.conftest import Api, Databases

pytestmark = pytest.mark.integration

WEB = "http://localhost:13000"


@dataclass
class G:
    api: Api
    fake: gh.FakeGitHub

    async def authorize(self, start: httpx.Response) -> tuple[str, str]:
        """Follow the authorize URL like a browser and return (code, state) from the callback."""
        assert start.status_code == 200, start.text
        url = start.json()["authorize_url"]
        async with httpx.AsyncClient() as browser:
            r = await browser.get(url, follow_redirects=False)
        assert r.status_code == 302, r.text
        location = r.headers["location"]
        assert location.startswith(f"{WEB}/auth/github/callback?")
        q = parse_qs(urlsplit(location).query)
        return q["code"][0], q["state"][0]

    async def sign_in(self, invitation_token: str | None = None) -> httpx.Response:
        body = {"invitation_token": invitation_token} if invitation_token else {}
        code, state = await self.authorize(await self.api.post("/auth/github/start", json=body))
        return await self.api.post("/auth/github/callback", json={"code": code, "state": state})

    async def link(self, token: str) -> httpx.Response:
        code, state = await self.authorize(
            await self.api.post("/me/identities/github/start", token)
        )
        return await self.api.post(
            "/me/identities/github", token, json={"code": code, "state": state}
        )

    async def identities(self, token: str) -> dict[str, Any]:
        data: dict[str, Any] = (await self.api.get("/me/identities", token)).json()
        return data


def problem(r: httpx.Response) -> str:
    return str(r.json()["type"]).removeprefix("urn:nimbora:problem:")


@pytest.fixture
async def g(
    make_settings: SettingsFactory, databases: Databases, redis_url: str, clean_state: None
) -> AsyncIterator[G]:
    private, public = gh.make_keypair()
    fake = gh.FakeGitHub(public_key=public, repo_files={})
    async with gh.FakeGitHubServer(fake) as server:
        settings = make_settings(
            database_url=databases.app_url,
            redis_url=redis_url,
            github_app_id=gh.APP_ID,
            github_app_slug="nimbora-test",
            github_client_id=gh.CLIENT_ID,
            github_client_secret=gh.CLIENT_SECRET,
            github_private_key=private,
            github_webhook_secret=gh.WEBHOOK_SECRET,
            github_api_url=server.url,
            github_web_url=server.url,
            public_web_url=WEB,
        )
        async with client_for(create_app(settings)) as client:
            yield G(Api(client), server)


async def test_new_user_signs_up_and_back_in(g: G, owner_db: asyncpg.Connection) -> None:
    assert (await g.api.get("/auth/providers")).json() == {"github": True}
    start = await g.api.post("/auth/github/start", json={})
    q = parse_qs(urlsplit(start.json()["authorize_url"]).query)
    assert q["code_challenge_method"] == ["S256"]
    assert q["redirect_uri"] == [f"{WEB}/auth/github/callback"]
    assert q["state"] == [start.json()["state"]]

    first = await g.sign_in()
    assert first.status_code == 200, first.text
    assert first.json()["created"] is True
    user = first.json()["user"]
    assert (user["email"], user["display_name"]) == ("alice@example.com", "Octo Alice")
    token = first.json()["token"]
    ids = await g.identities(token)
    assert ids["has_password"] is False
    assert [(i["provider"], i["login"]) for i in ids["identities"]] == [("github", "octo-alice")]
    assert ids["identities"][0]["last_login_at"] is not None
    # No password: password sign-in cannot work, and GitHub cannot be unlinked.
    assert (
        await g.api.post(
            "/auth/login", json={"email": "alice@example.com", "password": "anything at all"}
        )
    ).status_code == 401
    assert (await g.api.delete("/me/identities/github", token)).status_code == 409

    g.fake.account.login = "octo-alice-renamed"  # logins can change; the user ID cannot
    again = await g.sign_in()
    assert again.status_code == 200, again.text
    assert again.json()["created"] is False
    assert again.json()["user"]["id"] == user["id"]
    renamed = await g.identities(again.json()["token"])
    assert renamed["identities"][0]["login"] == "octo-alice-renamed"

    rows = await owner_db.fetch("SELECT action, metadata FROM audit_events ORDER BY id")
    got = [(r["action"], r["metadata"]) for r in rows]
    assert ("auth.signup", '{"method": "github"}') in got
    assert [a for a, _ in got].count("auth.login") == 2


async def test_state_is_single_use_and_purpose_bound(g: G) -> None:
    code, state = await g.authorize(await g.api.post("/auth/github/start", json={}))
    ok = await g.api.post("/auth/github/callback", json={"code": code, "state": state})
    assert ok.status_code == 200, ok.text
    replay = await g.api.post("/auth/github/callback", json={"code": code, "state": state})
    assert (replay.status_code, problem(replay)) == (400, "github-state-invalid")
    forged = await g.api.post("/auth/github/callback", json={"code": code, "state": "x" * 43})
    assert problem(forged) == "github-state-invalid"

    # A link state cannot finish a sign-in, and a sign-in state cannot finish a link.
    token = ok.json()["token"]
    code, state = await g.authorize(await g.api.post("/me/identities/github/start", token))
    wrong = await g.api.post("/auth/github/callback", json={"code": code, "state": state})
    assert problem(wrong) == "github-state-invalid"


async def test_existing_email_is_never_linked_automatically(
    g: G, owner_db: asyncpg.Connection
) -> None:
    password_token = await g.api.signup("alice@example.com")
    refused = await g.sign_in()
    assert (refused.status_code, problem(refused)) == (409, "github-email-exists")
    assert await owner_db.fetchval("SELECT count(*) FROM user_identities") == 0
    assert await owner_db.fetchval("SELECT count(*) FROM users") == 1

    linked = await g.link(password_token)
    assert linked.status_code == 200, linked.text
    assert linked.json()["login"] == "octo-alice"
    via_github = await g.sign_in()
    assert via_github.status_code == 200, via_github.text
    assert via_github.json()["user"]["id"] == (await g.api.me(password_token))["id"]

    ids = await g.identities(password_token)
    assert ids["has_password"] is True
    assert (await g.api.delete("/me/identities/github", password_token)).status_code == 204
    assert problem(await g.sign_in()) == "github-email-exists"
    actions = {r["action"] for r in await owner_db.fetch("SELECT action FROM audit_events")}
    assert {"user.identity_link", "user.identity_unlink", "auth.login_failed"} <= actions


async def test_link_conflicts_and_session_binding(g: G) -> None:
    alice = (await g.sign_in()).json()["token"]  # octo-alice is now linked to Alice
    bob = await g.api.signup("bob@example.com")
    taken = await g.link(bob)
    assert (taken.status_code, problem(taken)) == (409, "identity-conflict")

    g.fake.account = gh.GitHubAccount(id=5550002, login="octo-bob", emails=[])
    twice = await g.link(alice)  # Alice already has a GitHub account
    assert problem(twice) == "identity-conflict"

    # A link flow started by Alice cannot be finished by Bob's session.
    code, state = await g.authorize(await g.api.post("/me/identities/github/start", alice))
    stolen = await g.api.post("/me/identities/github", bob, json={"code": code, "state": state})
    assert problem(stolen) == "github-state-invalid"

    org_token = await g.api.create_org(bob, "acme")
    assert org_token["slug"] == "acme"
    api_token = (
        await g.api.post("/orgs/acme/tokens", bob, json={"name": "ci", "scopes": ["project:read"]})
    ).json()["token"]
    assert (await g.api.post("/me/identities/github/start", api_token)).status_code == 403


async def test_signup_rules_apply(
    make_settings: SettingsFactory, databases: Databases, redis_url: str, clean_state: None
) -> None:
    private, public = gh.make_keypair()
    fake = gh.FakeGitHub(public_key=public, repo_files={})
    async with gh.FakeGitHubServer(fake) as server:
        settings = make_settings(
            database_url=databases.app_url, redis_url=redis_url, github_app_id=gh.APP_ID,
            github_app_slug="nimbora-test", github_client_id=gh.CLIENT_ID,
            github_client_secret=gh.CLIENT_SECRET, github_private_key=private,
            github_webhook_secret=gh.WEBHOOK_SECRET, github_api_url=server.url,
            github_web_url=server.url, public_web_url=WEB, signup_enabled=False,
        )  # fmt: skip
        async with client_for(create_app(settings)) as client:
            g = G(Api(client), server)
            owner = await g.api.signup("owner@example.com")  # first user is always allowed
            await g.api.create_org(owner, "acme")

            closed = await g.sign_in()
            assert (closed.status_code, problem(closed)) == (403, "signup-closed")

            other = await g.api.post(
                "/orgs/acme/invitations", owner, json={"email": "x@example.com", "role": "viewer"}
            )
            mismatch = await g.sign_in(other.json()["token"])
            assert problem(mismatch) == "invalid-invitation"

            invite = await g.api.post(
                "/orgs/acme/invitations", owner,
                json={"email": "alice@example.com", "role": "developer"},
            )  # fmt: skip
            joined = await g.sign_in(invite.json()["token"])
            assert joined.status_code == 200, joined.text
            orgs = (await g.api.get("/orgs", joined.json()["token"])).json()
            assert [(o["slug"], o["role"]) for o in orgs] == [("acme", "developer")]

            fake.account = gh.GitHubAccount(
                id=5550003,
                login="unverified",
                emails=[{"email": "u@example.com", "primary": True, "verified": False}],
            )
            unverified = await g.sign_in()
            assert problem(unverified) == "github-no-verified-email"


async def test_disabled_user_is_refused(g: G, owner_db: asyncpg.Connection) -> None:
    await g.sign_in()
    await owner_db.execute("UPDATE users SET is_disabled = true")
    refused = await g.sign_in()
    assert (refused.status_code, problem(refused)) == (403, "account-disabled")


async def test_not_configured(api: Api) -> None:
    assert (await api.get("/auth/providers")).json() == {"github": False}
    assert (await api.post("/auth/github/start", json={})).status_code == 503
