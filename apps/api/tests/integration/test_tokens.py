from __future__ import annotations

from typing import Any

import asyncpg
import pytest

from tests.integration.conftest import Api

pytestmark = pytest.mark.integration


async def make_token(api: Api, session: str, org: str, scopes: list[str], **extra: Any) -> str:
    response = await api.post(
        f"/orgs/{org}/tokens", session, json={"name": "ci", "scopes": scopes, **extra}
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["token"].startswith("nbt_")
    assert body["api_token"]["token_prefix"] == body["token"][:12]
    token: str = body["token"]
    return token


async def test_token_scopes_limit_access(api: Api, owner_db: asyncpg.Connection) -> None:
    owner = await api.signup("owner@example.com")
    await api.create_org(owner, "acme")
    read_only = await make_token(api, owner, "acme", ["project:read", "org:read"])

    assert (await api.get("/orgs/acme/projects", read_only)).status_code == 200
    assert (
        await api.post("/orgs/acme/projects", read_only, json={"slug": "w", "name": "W"})
    ).status_code == 403
    denial = await owner_db.fetchrow(
        "SELECT actor_type, actor_id, on_behalf_of_user_id FROM audit_events "
        "WHERE action = 'authz.denied'"
    )
    assert denial is not None
    assert denial["actor_type"] == "api_token"
    assert denial["on_behalf_of_user_id"] is not None


async def test_tokens_are_confined_to_their_org(api: Api) -> None:
    owner = await api.signup("owner@example.com")
    await api.create_org(owner, "acme")
    await api.create_org(owner, "globex")
    token = await make_token(api, owner, "acme", ["org:read", "project:read"])
    assert (await api.get("/orgs/globex", token)).status_code == 404
    assert [o["slug"] for o in (await api.get("/orgs", token)).json()] == ["acme"]


async def test_tokens_cannot_use_account_endpoints_or_mint_tokens(api: Api) -> None:
    owner = await api.signup("owner@example.com")
    await api.create_org(owner, "acme")
    token = await make_token(api, owner, "acme", ["org:read"])
    assert (await api.get("/me", token)).status_code == 403
    assert (await api.post("/auth/logout", token)).status_code == 403
    assert (await api.post("/orgs", token, json={"slug": "x", "name": "x"})).status_code == 403
    assert (await api.get("/orgs/acme/tokens", token)).status_code == 403


async def test_token_scopes_cannot_exceed_role_or_include_token_admin(api: Api) -> None:
    owner = await api.signup("owner@example.com")
    await api.create_org(owner, "acme")
    viewer = await api.add_member(owner, "acme", "viewer@example.com", "viewer")
    too_much = await api.post(
        "/orgs/acme/tokens", viewer, json={"name": "x", "scopes": ["project:write"]}
    )
    assert too_much.status_code == 403
    for scope in ("token:write", "token:admin", "owner:manage"):
        r = await api.post("/orgs/acme/tokens", owner, json={"name": "x", "scopes": [scope]})
        assert r.status_code == 403, scope
    unknown = await api.post("/orgs/acme/tokens", owner, json={"name": "x", "scopes": ["root"]})
    assert unknown.status_code == 422
    long = await api.post(
        "/orgs/acme/tokens", owner,
        json={"name": "x", "scopes": ["org:read"], "expires_in_days": 400},
    )  # fmt: skip
    assert long.status_code == 422


async def test_token_follows_creator_role_and_membership(api: Api) -> None:
    owner = await api.signup("owner@example.com")
    await api.create_org(owner, "acme")
    dev = await api.add_member(owner, "acme", "dev@example.com", "developer")
    token = await make_token(api, dev, "acme", ["project:read", "project:write"])
    assert (
        await api.post("/orgs/acme/projects", token, json={"slug": "a", "name": "A"})
    ).status_code == 201

    members = (await api.get("/orgs/acme/members", owner)).json()["items"]
    dev_id = next(m["user_id"] for m in members if m["email"] == "dev@example.com")
    await api.patch(f"/orgs/acme/members/{dev_id}", owner, json={"role": "viewer"})
    assert (
        await api.post("/orgs/acme/projects", token, json={"slug": "b", "name": "B"})
    ).status_code == 403

    await api.delete(f"/orgs/acme/members/{dev_id}", owner)
    assert (await api.get("/orgs/acme/projects", token)).status_code == 401


async def test_token_listing_revocation_and_expiry(api: Api, owner_db: asyncpg.Connection) -> None:
    owner = await api.signup("owner@example.com")
    await api.create_org(owner, "acme")
    dev = await api.add_member(owner, "acme", "dev@example.com", "developer")
    dev_token = await make_token(api, dev, "acme", ["org:read"])
    await make_token(api, owner, "acme", ["org:read"])

    assert len((await api.get("/orgs/acme/tokens", dev)).json()["items"]) == 1
    all_tokens = (await api.get("/orgs/acme/tokens", owner)).json()["items"]
    assert len(all_tokens) == 2
    dev_user_id = (await api.me(dev))["id"]
    owners_token = next(t for t in all_tokens if t["user_id"] != dev_user_id)
    # A developer cannot revoke someone else's token (and cannot tell it exists).
    assert (await api.delete(f"/orgs/acme/tokens/{owners_token['id']}", dev)).status_code == 404

    dev_token_id = next(t["id"] for t in all_tokens if t["id"] != owners_token["id"])
    assert (await api.delete(f"/orgs/acme/tokens/{dev_token_id}", owner)).status_code == 204
    assert (await api.get("/orgs/acme", dev_token)).status_code == 401

    fresh = await make_token(api, owner, "acme", ["org:read"])
    await owner_db.execute("UPDATE api_tokens SET expires_at = now() - interval '1 second'")
    assert (await api.get("/orgs/acme", fresh)).status_code == 401
