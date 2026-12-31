"""Phase 5c: limits on log and metric reads (no worker needed)."""

from __future__ import annotations

import pytest

from nimbora.main import create_app
from tests.conftest import SettingsFactory, client_for
from tests.integration.conftest import Api, Databases

pytestmark = pytest.mark.integration


async def test_reads_are_rate_limited_per_user(
    make_settings: SettingsFactory, databases: Databases, redis_url: str, clean_state: None
) -> None:
    settings = make_settings(
        database_url=databases.app_url, redis_url=redis_url, observability_reads_per_minute=2
    )
    async with client_for(create_app(settings)) as client:
        api = Api(client)
        owner = await api.signup("owner@example.com")
        await api.create_org(owner, "acme")
        await api.post("/orgs/acme/projects", owner, json={"slug": "web", "name": "Web"})
        await api.post(
            "/orgs/acme/projects/web/environments", owner,
            json={"name": "production", "kind": "production"},
        )  # fmt: skip
        url = "/orgs/acme/projects/web/environments/production"
        # No workflow service in this test: allowed reads fail with 503, the third is limited.
        assert (await api.get(f"{url}/logs", owner)).status_code == 503
        assert (await api.get(f"{url}/metrics", owner)).status_code == 503
        limited = await api.get(f"{url}/logs", owner)
        assert limited.status_code == 429
        assert "Retry-After" in limited.headers
        other = await api.signup("other@example.com")
        await api.create_org(other, "other")
        assert (await api.get(f"{url}/logs", other)).status_code == 404  # not their environment
