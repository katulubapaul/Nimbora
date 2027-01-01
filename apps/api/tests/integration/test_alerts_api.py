"""Phase 5d: alert rules and channels through the API (no worker needed)."""

from __future__ import annotations

from collections.abc import AsyncIterator

import asyncpg
import pytest

from nimbora.main import create_app
from tests.conftest import SettingsFactory, client_for
from tests.integration.conftest import Api, Databases
from tests.integration.test_tokens import make_token

pytestmark = pytest.mark.integration

CHANNELS = "/orgs/acme/notification-channels"
ALERTS = "/orgs/acme/projects/web/environments/production/alerts"
HOOK = "https://hooks.slack.example/services/T000/B000/very-secret-token"


@pytest.fixture
async def a(
    make_settings: SettingsFactory, databases: Databases, redis_url: str, clean_state: None
) -> AsyncIterator[tuple[Api, str]]:
    settings = make_settings(
        database_url=databases.app_url, redis_url=redis_url, smtp_host="mail.example",
        smtp_from="alerts@example.com",
    )  # fmt: skip
    async with client_for(create_app(settings)) as client:
        api = Api(client)
        owner = await api.signup("owner@example.com")
        await api.create_org(owner, "acme")
        await api.post("/orgs/acme/projects", owner, json={"slug": "web", "name": "Web"})
        await api.post(
            "/orgs/acme/projects/web/environments", owner,
            json={"name": "production", "kind": "production"},
        )  # fmt: skip
        yield api, owner


async def test_channels_keep_webhook_urls_secret(
    a: tuple[Api, str], owner_db: asyncpg.Connection
) -> None:
    api, owner = a
    r = await api.post(CHANNELS, owner, json={"kind": "webhook", "name": "Slack", "url": HOOK})
    assert r.status_code == 201, r.text
    created = r.json()
    assert created["signing_secret"].startswith("nbs_")
    assert created["channel"]["webhook_host"] == "hooks.slack.example"
    listed = (await api.get(CHANNELS, owner)).json()
    assert "very-secret-token" not in str(listed)
    assert created["signing_secret"] not in str(listed)
    assert (listed["email_enabled"], listed["webhooks_enabled"]) == (True, True)
    row = await owner_db.fetchrow(
        "SELECT webhook_ciphertext, secret_ciphertext FROM notification_channels"
    )
    assert row is not None
    assert b"very-secret-token" not in row["webhook_ciphertext"]
    events = await owner_db.fetch("SELECT metadata::text AS m FROM audit_events")
    assert all("very-secret-token" not in e["m"] for e in events)

    for bad in ("http://hooks.example.com/x", "https://user:pw@hooks.example.com/", "nope"):
        r = await api.post(CHANNELS, owner, json={"kind": "webhook", "name": "x", "url": bad})
        assert r.status_code == 422, bad
        assert bad not in r.text  # input is never echoed
    dup = await api.post(CHANNELS, owner, json={"kind": "webhook", "name": "Slack", "url": HOOK})
    assert dup.status_code == 409

    cid = created["channel"]["id"]
    r = await api.patch(f"{CHANNELS}/{cid}", owner, json={"url": HOOK + "-2", "enabled": False})
    assert r.status_code == 200, r.text
    assert r.json()["enabled"] is False
    assert (await api.delete(f"{CHANNELS}/{cid}", owner)).status_code == 204


async def test_email_channels_only_reach_members(a: tuple[Api, str]) -> None:
    api, owner = a
    me = (await api.me(owner))["id"]
    stranger = await api.signup("stranger@example.com")
    stranger_id = (await api.me(stranger))["id"]
    r = await api.post(
        CHANNELS, owner, json={"kind": "email", "name": "Team", "recipients": [stranger_id]}
    )
    assert r.status_code == 422
    assert "members" in r.json()["detail"]
    r = await api.post(CHANNELS, owner, json={"kind": "email", "name": "Team", "recipients": [me]})
    assert r.status_code == 201, r.text
    assert [x["email"] for x in r.json()["channel"]["recipients"]] == ["owner@example.com"]


async def test_rules_follow_what_the_target_can_measure(a: tuple[Api, str]) -> None:
    api, owner = a
    hook = (
        await api.post(CHANNELS, owner, json={"kind": "webhook", "name": "H", "url": HOOK})
    ).json()
    cid = hook["channel"]["id"]
    got = (await api.get(ALERTS, owner)).json()
    assert (got["target"], got["metrics"], got["checks_enabled"]) == (
        "local", ["down", "cpu", "memory", "vulnerabilities"], True,
    )  # fmt: skip
    r = await api.post(ALERTS, owner, json={"name": "Slow", "metric": "latency", "threshold": 1})
    assert r.status_code == 409  # not measurable for local deployments
    r = await api.post(ALERTS, owner, json={"name": "Budget", "metric": "cost", "threshold": 50})
    assert r.status_code == 409  # local deployments have no cloud cost
    r = await api.post(
        ALERTS, owner,
        json={"name": "Busy", "metric": "cpu", "threshold": 80, "duration_minutes": 5,
              "channel_ids": [cid]},
    )  # fmt: skip
    assert r.status_code == 201, r.text
    rule = r.json()
    assert rule["description"] == "CPU above 80 % of the app's allowance for 5 min"
    assert (rule["state"], rule["channel_ids"]) == ("ok", [cid])
    bad = await api.post(ALERTS, owner, json={"name": "x", "metric": "cpu", "duration_minutes": 61})
    assert bad.status_code == 422
    missing = await api.post(
        ALERTS, owner,
        json={"name": "x", "metric": "down", "channel_ids": ["00000000-0000-0000-0000-000000000000"]},
    )  # fmt: skip
    assert missing.status_code == 409
    r = await api.patch(f"{ALERTS}/{rule['id']}", owner, json={"threshold": 90, "enabled": False})
    assert (r.json()["threshold"], r.json()["enabled"]) == (90, False)

    # Deleting the channel removes it from rules.
    await api.delete(f"{CHANNELS}/{cid}", owner)
    assert (await api.get(ALERTS, owner)).json()["rules"][0]["channel_ids"] == []
    assert (await api.delete(f"{ALERTS}/{rule['id']}", owner)).status_code == 204


async def test_permissions_and_isolation(a: tuple[Api, str]) -> None:
    api, owner = a
    dev = await api.add_member(owner, "acme", "dev@example.com", "developer")
    assert (await api.get(ALERTS, dev)).status_code == 200
    assert (await api.get(CHANNELS, dev)).status_code == 200
    r = await api.post(ALERTS, dev, json={"name": "x", "metric": "down"})
    assert r.status_code == 403  # alerts:write is for admins
    assert (
        await api.post(CHANNELS, dev, json={"kind": "webhook", "name": "x", "url": HOOK})
    ).status_code == 403
    token = await make_token(api, owner, "acme", ["environment:read", "alerts:write"])
    assert (await api.post(ALERTS, token, json={"name": "t", "metric": "down"})).status_code == 201
    other = await api.signup("other@example.com")
    await api.create_org(other, "other")
    assert (await api.get(ALERTS, other)).status_code == 404
    assert (await api.get(CHANNELS, other)).status_code == 404


async def test_without_keys_or_smtp(
    make_settings: SettingsFactory, databases: Databases, redis_url: str, clean_state: None
) -> None:
    settings = make_settings(database_url=databases.app_url, redis_url=redis_url, secrets_key=None)
    async with client_for(create_app(settings)) as client:
        api = Api(client)
        owner = await api.signup("owner@example.com")
        await api.create_org(owner, "acme")
        me = (await api.me(owner))["id"]
        r = await api.post(CHANNELS, owner, json={"kind": "webhook", "name": "x", "url": HOOK})
        assert r.status_code == 503
        assert "NIMBORA_SECRETS_KEY" in r.json()["detail"]
        r = await api.post(CHANNELS, owner, json={"kind": "email", "name": "x", "recipients": [me]})
        assert r.status_code == 503
        assert "SMTP" in r.json()["detail"]
        assert (await api.get(CHANNELS, owner)).json()["webhooks_enabled"] is False
