from __future__ import annotations

import asyncpg
import pytest

from tests.integration.conftest import Api

pytestmark = pytest.mark.integration


async def member_id(api: Api, token: str, org: str, email: str) -> str:
    members = (await api.get(f"/orgs/{org}/members", token)).json()["items"]
    return next(m["user_id"] for m in members if m["email"] == email)


async def test_create_and_list_orgs(api: Api) -> None:
    token = await api.signup("alice@example.com")
    org = await api.create_org(token, "Acme", "Acme Inc")  # slug is lowercased
    assert org["slug"] == "acme"
    assert org["role"] == "owner"
    assert "owner:manage" in org["permissions"]
    listed = (await api.get("/orgs", token)).json()
    assert [o["slug"] for o in listed] == ["acme"]
    assert (await api.post("/orgs", token, json={"slug": "acme", "name": "x"})).status_code == 409


@pytest.mark.parametrize("slug", ["-acme", "acme-", "a_b", "a" * 41, "ác", ""])
async def test_invalid_slugs(api: Api, slug: str) -> None:
    token = await api.signup("alice@example.com")
    assert (await api.post("/orgs", token, json={"slug": slug, "name": "x"})).status_code == 422


async def test_non_members_get_404_everywhere(api: Api) -> None:
    alice = await api.signup("alice@example.com")
    mallory = await api.signup("mallory@example.com")
    await api.create_org(alice, "acme")
    await api.post("/orgs/acme/projects", alice, json={"slug": "web", "name": "Web"})
    for method, path in [
        ("GET", "/orgs/acme"),
        ("PATCH", "/orgs/acme"),
        ("GET", "/orgs/acme/members"),
        ("GET", "/orgs/acme/projects"),
        ("GET", "/orgs/acme/projects/web"),
        ("DELETE", "/orgs/acme/projects/web"),
        ("GET", "/orgs/acme/audit-events"),
        ("GET", "/orgs/acme/tokens"),
        ("GET", "/orgs/does-not-exist"),
    ]:
        kwargs = {"json": {"name": "x"}} if method == "PATCH" else {}
        response = await api.request(method, path, mallory, **kwargs)
        assert response.status_code == 404, (method, path, response.text)
    assert (await api.get("/orgs", mallory)).json() == []


async def test_role_permissions_and_denials_are_audited(
    api: Api, owner_db: asyncpg.Connection
) -> None:
    owner = await api.signup("owner@example.com")
    await api.create_org(owner, "acme")
    viewer = await api.add_member(owner, "acme", "viewer@example.com", "viewer")
    dev = await api.add_member(owner, "acme", "dev@example.com", "developer")

    assert (await api.get("/orgs/acme/projects", viewer)).status_code == 200
    denied = await api.post("/orgs/acme/projects", viewer, json={"slug": "web", "name": "Web"})
    assert denied.status_code == 403
    assert "project:write" in denied.json()["detail"]
    assert (
        await api.post("/orgs/acme/projects", dev, json={"slug": "web", "name": "W"})
    ).status_code == 201
    assert (await api.delete("/orgs/acme/projects/web", dev)).status_code == 403
    assert (await api.get("/orgs/acme/audit-events", dev)).status_code == 403
    assert (await api.patch("/orgs/acme", dev, json={"name": "Renamed"})).status_code == 403

    denials = await owner_db.fetch(
        "SELECT metadata->>'permission' AS p FROM audit_events WHERE action = 'authz.denied' "
        "ORDER BY id"
    )
    assert [d["p"] for d in denials] == [
        "project:write",
        "project:delete",
        "audit:read",
        "org:write",
    ]


async def test_owner_rules_and_last_owner_invariant(api: Api) -> None:
    owner = await api.signup("owner@example.com")
    await api.create_org(owner, "acme")
    admin = await api.add_member(owner, "acme", "admin@example.com", "admin")
    await api.add_member(owner, "acme", "dev@example.com", "developer")
    owner_id = await member_id(api, owner, "acme", "owner@example.com")
    dev_id = await member_id(api, owner, "acme", "dev@example.com")
    admin_id = await member_id(api, owner, "acme", "admin@example.com")

    # Admins manage non-owners but cannot touch owners or grant ownership.
    assert (
        await api.patch(f"/orgs/acme/members/{dev_id}", admin, json={"role": "viewer"})
    ).status_code == 200
    assert (
        await api.patch(f"/orgs/acme/members/{dev_id}", admin, json={"role": "owner"})
    ).status_code == 403
    assert (
        await api.patch(f"/orgs/acme/members/{owner_id}", admin, json={"role": "viewer"})
    ).status_code == 403
    assert (await api.delete(f"/orgs/acme/members/{owner_id}", admin)).status_code == 403
    invite_owner = await api.post(
        "/orgs/acme/invitations", admin, json={"email": "x@example.com", "role": "owner"}
    )
    assert invite_owner.status_code == 403

    # The only owner cannot demote or remove themselves.
    assert (
        await api.patch(f"/orgs/acme/members/{owner_id}", owner, json={"role": "admin"})
    ).status_code == 409
    assert (await api.delete(f"/orgs/acme/members/{owner_id}", owner)).status_code == 409

    # With a second owner, the first can step down.
    assert (
        await api.patch(f"/orgs/acme/members/{admin_id}", owner, json={"role": "owner"})
    ).status_code == 200
    assert (
        await api.patch(f"/orgs/acme/members/{owner_id}", owner, json={"role": "admin"})
    ).status_code == 200


async def test_members_can_leave_and_lose_access(api: Api) -> None:
    owner = await api.signup("owner@example.com")
    await api.create_org(owner, "acme")
    dev = await api.add_member(owner, "acme", "dev@example.com", "developer")
    dev_id = await member_id(api, owner, "acme", "dev@example.com")
    viewer = await api.add_member(owner, "acme", "viewer@example.com", "viewer")

    # A viewer cannot remove someone else, but anyone can leave.
    assert (await api.delete(f"/orgs/acme/members/{dev_id}", viewer)).status_code == 403
    assert (await api.delete(f"/orgs/acme/members/{dev_id}", dev)).status_code == 204
    assert (await api.get("/orgs/acme", dev)).status_code == 404


async def test_invitation_flow(api: Api, owner_db: asyncpg.Connection) -> None:
    owner = await api.signup("owner@example.com")
    await api.create_org(owner, "acme")
    existing = await api.signup("bob@example.com")

    created = await api.post(
        "/orgs/acme/invitations", owner, json={"email": "Bob@Example.com", "role": "developer"}
    )
    assert created.status_code == 201
    token = created.json()["token"]
    assert token.startswith("nbi_")
    stored = await owner_db.fetchval(
        "SELECT count(*) FROM invitations WHERE token_hash IS NOT NULL"
    )
    assert stored == 1

    # Someone else cannot use Bob's invitation.
    eve = await api.signup("eve@example.com")
    assert (await api.post("/invitations/accept", eve, json={"token": token})).status_code == 404

    accepted = await api.post("/invitations/accept", existing, json={"token": token})
    assert accepted.status_code == 200
    assert accepted.json()["role"] == "developer"
    # Single use.
    again = await api.post("/invitations/accept", existing, json={"token": token})
    assert again.status_code == 404
    listed = (await api.get("/orgs/acme/invitations", owner)).json()["items"]
    assert listed[0]["status"] == "accepted"
    # Already a member.
    dup = await api.post(
        "/orgs/acme/invitations", owner, json={"email": "bob@example.com", "role": "viewer"}
    )
    assert dup.status_code == 409


async def test_invitation_revocation_and_expiry(api: Api, owner_db: asyncpg.Connection) -> None:
    owner = await api.signup("owner@example.com")
    await api.create_org(owner, "acme")
    first = (
        await api.post(
            "/orgs/acme/invitations", owner, json={"email": "a@example.com", "role": "viewer"}
        )
    ).json()
    revoke = await api.delete(f"/orgs/acme/invitations/{first['invitation']['id']}", owner)
    assert revoke.status_code == 204
    user = await api.signup("a@example.com")
    assert (
        await api.post("/invitations/accept", user, json={"token": first["token"]})
    ).status_code == 404

    second = (
        await api.post(
            "/orgs/acme/invitations", owner, json={"email": "a@example.com", "role": "viewer"}
        )
    ).json()
    await owner_db.execute("UPDATE invitations SET expires_at = now() - interval '1 second'")
    assert (
        await api.post("/invitations/accept", user, json={"token": second["token"]})
    ).status_code == 404

    bad_signup = await api.post(
        "/auth/signup",
        json={
            "email": "c@example.com",
            "password": "correct horse battery staple",
            "display_name": "C",
            "invitation_token": second["token"],
        },
    )
    assert bad_signup.status_code == 400


async def test_tenant_isolation_between_orgs_with_same_project_slug(api: Api) -> None:
    alice = await api.signup("alice@example.com")
    bob = await api.signup("bob@example.com")
    await api.create_org(alice, "acme")
    await api.create_org(bob, "globex")
    for token, org in ((alice, "acme"), (bob, "globex")):
        r = await api.post(f"/orgs/{org}/projects", token, json={"slug": "web", "name": org})
        assert r.status_code == 201
    acme = (await api.get("/orgs/acme/projects", alice)).json()["items"]
    assert [p["name"] for p in acme] == ["acme"]
    assert (await api.get("/orgs/globex/projects/web", alice)).status_code == 404


async def test_get_and_rename_org(api: Api) -> None:
    owner = await api.signup("owner@example.com")
    await api.create_org(owner, "acme", "Acme")
    viewer = await api.add_member(owner, "acme", "viewer@example.com", "viewer")
    got = (await api.get("/orgs/acme", viewer)).json()
    assert (got["name"], got["role"]) == ("Acme", "viewer")
    assert "project:write" not in got["permissions"]
    renamed = await api.patch("/orgs/acme", owner, json={"name": "Acme Corp"})
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "Acme Corp"
    assert (await api.patch("/orgs/acme", owner, json={"name": ""})).status_code == 422
