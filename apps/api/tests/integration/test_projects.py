from __future__ import annotations

import asyncpg
import pytest

from tests.integration.conftest import Api

pytestmark = pytest.mark.integration


async def setup_org(api: Api) -> str:
    token = await api.signup("owner@example.com")
    await api.create_org(token, "acme")
    return token


async def test_project_crud(api: Api) -> None:
    token = await setup_org(api)
    created = await api.post(
        "/orgs/acme/projects", token, json={"slug": "web", "name": "Web", "description": "Site"}
    )
    assert created.status_code == 201
    assert created.json()["description"] == "Site"
    assert (
        await api.post("/orgs/acme/projects", token, json={"slug": "web", "name": "x"})
    ).status_code == 409

    updated = await api.patch(
        "/orgs/acme/projects/web", token, json={"name": "Website", "description": ""}
    )
    assert updated.status_code == 200
    assert updated.json()["name"] == "Website"
    assert updated.json()["description"] is None
    assert (await api.get("/orgs/acme/projects/nope", token)).status_code == 404
    assert (await api.delete("/orgs/acme/projects/web", token)).status_code == 204
    assert (await api.get("/orgs/acme/projects/web", token)).status_code == 404


async def test_environment_crud_and_cascade(api: Api, owner_db: asyncpg.Connection) -> None:
    token = await setup_org(api)
    await api.post("/orgs/acme/projects", token, json={"slug": "web", "name": "Web"})
    base = "/orgs/acme/projects/web/environments"
    prod = await api.post(
        base, token, json={"name": "production", "kind": "production", "protected": True}
    )
    assert prod.status_code == 201
    assert prod.json()["protected"] is True
    assert (
        await api.post(base, token, json={"name": "production", "kind": "staging"})
    ).status_code == 409
    assert (await api.post(base, token, json={"name": "qa", "kind": "testing"})).status_code == 422
    await api.post(base, token, json={"name": "staging", "kind": "staging"})

    listed = (await api.get(base, token)).json()["items"]
    assert [e["name"] for e in listed] == ["production", "staging"]
    patched = await api.patch(f"{base}/staging", token, json={"protected": True})
    assert patched.json()["protected"] is True
    assert (await api.delete(f"{base}/staging", token)).status_code == 204

    assert (await api.delete("/orgs/acme/projects/web", token)).status_code == 204
    remaining = await owner_db.fetchval("SELECT count(*) FROM environments")
    assert remaining == 0


async def test_pagination(api: Api) -> None:
    token = await setup_org(api)
    for i in range(5):
        await api.post("/orgs/acme/projects", token, json={"slug": f"p{i}", "name": f"P{i}"})
    seen: list[str] = []
    cursor = None
    while True:
        params = {"limit": 2, **({"cursor": cursor} if cursor else {})}
        page = (await api.get("/orgs/acme/projects", token, params=params)).json()
        seen += [p["slug"] for p in page["items"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert seen == ["p0", "p1", "p2", "p3", "p4"]
    assert (await api.get("/orgs/acme/projects", token, params={"limit": 500})).status_code == 422
    assert (
        await api.get("/orgs/acme/projects", token, params={"cursor": "nope"})
    ).status_code == 422


async def test_audit_log_records_changes_newest_first(api: Api) -> None:
    token = await setup_org(api)
    await api.post("/orgs/acme/projects", token, json={"slug": "web", "name": "Web"})
    await api.post(
        "/orgs/acme/projects/web/environments",
        token,
        json={"name": "production", "kind": "production"},
    )
    events = (await api.get("/orgs/acme/audit-events", token)).json()["items"]
    actions = [e["action"] for e in events]
    assert actions == ["environment.create", "project.create", "org.create"]
    assert all(e["outcome"] == "success" and e["actor_type"] == "user" for e in events)
    assert all(e["request_id"] for e in events)
