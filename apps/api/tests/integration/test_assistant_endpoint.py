"""Phase 6d: organizations' own OpenAI-compatible endpoints (sealed, pinned, opt-in per
instance) and the build and plan read tools. Two fake model servers: the instance's and the
organization's, so the tests can tell where each request went."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from temporalio.testing import WorkflowEnvironment

from nimbora.core.deps import set_tenant
from nimbora.core.runtime import Runtime
from nimbora.main import create_app
from nimbora.modules.assistant import providers
from nimbora.modules.assistant.activities import AssistantActivities
from nimbora.worker import build_worker
from tests.conftest import SettingsFactory, client_for
from tests.helpers.fake_llm import FakeLlm
from tests.integration.conftest import Api, Databases
from tests.integration.test_assistant_chat import CHAT, ENV, PROJECT, A
from tests.integration.test_tokens import make_token

pytestmark = pytest.mark.integration
ORG_KEY = "org-llm-key-7f3a9c2e51"
ENDPOINT = "/orgs/acme/assistant/endpoint"


class B(A):
    org_llm: FakeLlm
    make: SettingsFactory
    databases: Databases
    redis_url: str


@pytest.fixture
async def b(
    make_settings: SettingsFactory, databases: Databases, redis_url: str, clean_state: None,
    temporal_env: WorkflowEnvironment, owner_db: asyncpg.Connection, tmp_path: Path,
) -> AsyncIterator[B]:  # fmt: skip
    async with FakeLlm(answer="instance answer") as llm, FakeLlm(answer="org answer") as org:
        settings = make_settings(
            database_url=databases.app_url, redis_url=redis_url,
            temporal_address=temporal_env.client.service_client.config.target_host,
            temporal_task_queue=f"test-{uuid.uuid4().hex[:8]}",
            artifacts_dir=tmp_path / "artifacts",
            ai_provider="openai", ai_openai_base_url=llm.base_url, ai_openai_model="test-model",
            ai_org_endpoints_enabled=True, ai_org_endpoints_allow_private_networks=True,
        )  # fmt: skip
        runtime = Runtime.create(settings)
        try:
            async with (
                build_worker(temporal_env.client, runtime),
                client_for(create_app(settings)) as client,
            ):
                api = Api(client)
                owner = await api.signup("owner@example.com")
                o = await api.create_org(owner, "acme")
                project = (
                    await api.post(
                        "/orgs/acme/projects", owner, json={"slug": "web", "name": "Web"}
                    )
                ).json()
                env = (
                    await api.post(
                        f"{PROJECT}/environments", owner,
                        json={"name": "production", "kind": "production"},
                    )
                ).json()  # fmt: skip
                await api.patch("/orgs/acme", owner, json={"ai_enabled": True})
                x = B(
                    api, owner, uuid.UUID(o["id"]), uuid.UUID(project["id"]),
                    uuid.UUID(env["id"]), owner_db, llm, settings, temporal_env.client,
                )  # fmt: skip
                x.org_llm, x.make, x.databases, x.redis_url = (
                    org,
                    make_settings,
                    databases,
                    redis_url,
                )
                yield x
        finally:
            await runtime.close()


def org_url(b: B) -> str:
    return f"http://localhost:{b.org_llm.port}/v1"  # a name, so the Host header is checked


async def test_an_organization_uses_its_own_endpoint(b: B) -> None:
    st = (await b.api.get("/orgs/acme/assistant", b.owner)).json()
    assert (st["source"], st["model"]) == ("instance", "test-model")
    body = {"base_url": org_url(b), "model": "org-model", "api_key": ORG_KEY}

    # Admins only, signed in; the URL is checked.
    dev = await b.api.add_member(b.owner, "acme", "dev@example.com", "developer")
    assert (await b.api.request("PUT", ENDPOINT, dev, json=body)).status_code == 403
    token = await make_token(b.api, b.owner, "acme", ["org:write", "org:read"])
    assert (await b.api.request("PUT", ENDPOINT, token, json=body)).status_code == 403
    for bad in ("https://user:pw@example.com/v1", "https://example.com/v1?x=1", "ftp://x/v1"):
        r = await b.api.request("PUT", ENDPOINT, b.owner, json={**body, "base_url": bad})
        assert r.status_code == 422, bad
        assert ORG_KEY not in r.text
    r = await b.api.request("PUT", ENDPOINT, b.owner, json=body)
    assert r.status_code == 200, r.text
    got = r.json()
    assert (got["configured"], got["host"], got["model"], got["has_key"]) == (
        True, "localhost", "org-model", True,
    )  # fmt: skip
    assert ORG_KEY not in json.dumps((await b.api.get(ENDPOINT, dev)).json())
    stored = await b.db.fetchrow("SELECT * FROM org_ai_endpoints")
    assert stored is not None
    assert ORG_KEY.encode() not in bytes(stored["key_ciphertext"])
    assert str(b.org_llm.port).encode() not in bytes(stored["url_ciphertext"])
    audit = await b.db.fetchval(
        "SELECT metadata FROM audit_events WHERE action = 'ai.endpoint.set'"
    )
    assert "localhost" in str(audit)
    assert ORG_KEY not in str(audit)
    st = (await b.api.get("/orgs/acme/assistant", b.owner)).json()
    assert (st["source"], st["provider"], st["model"], st["available"]) == (
        "organization", "openai", "org-model", True,
    )  # fmt: skip

    # Requests go to the organization's endpoint with its key, pinned to the checked address.
    await b.api.request(
        "PUT", f"{ENV}/variables/LEAK", b.owner, json={"value": ORG_KEY, "secret": False}
    )
    b.org_llm.script = [[("list_variables", {})], "org answer"]
    r = await b.api.post(f"{CHAT}/conversations", b.owner, json={"question": "Hi"})
    assert r.status_code == 202, r.text
    for _ in range(300):
        conv = (await b.api.get(f"{CHAT}/conversations/{r.json()['id']}", b.owner)).json()
        if conv["turns"][0]["status"] in ("succeeded", "failed"):
            break
        await asyncio.sleep(0.1)
    turn = conv["turns"][0]
    assert (turn["status"], turn["answer"], turn["model"]) == (
        "succeeded",
        "org answer",
        "org-model",
    )
    assert b.llm.requests == []  # nothing went to the instance's provider
    assert len(b.org_llm.requests) == 2
    assert b.org_llm.headers[0]["authorization"] == f"Bearer {ORG_KEY}"
    assert b.org_llm.headers[0]["host"] == f"localhost:{b.org_llm.port}"
    assert ORG_KEY not in json.dumps(b.org_llm.requests)  # redacted from the variable's value
    ask = await b.db.fetchval(
        "SELECT metadata FROM audit_events WHERE action = 'ai.ask' ORDER BY created_at DESC"
    )
    assert "organization" in str(ask)

    # Keep the key when it is omitted; an empty key removes it.
    r = await b.api.request("PUT", ENDPOINT, b.owner, json={"base_url": org_url(b), "model": "m2"})
    assert (r.json()["model"], r.json()["has_key"]) == ("m2", True)
    r = await b.api.request(
        "PUT", ENDPOINT, b.owner, json={"base_url": org_url(b), "model": "m2", "api_key": ""}
    )
    assert r.json()["has_key"] is False

    # If the instance stops allowing organization endpoints, nothing is sent anywhere else.
    off = b.make(
        database_url=b.databases.app_url, redis_url=b.redis_url,
        temporal_address=b.settings.temporal_address,
        temporal_task_queue=b.settings.temporal_task_queue,
        ai_provider="openai", ai_openai_base_url=b.llm.base_url, ai_openai_model="test-model",
    )  # fmt: skip
    async with client_for(create_app(off)) as client:
        api = Api(client)
        st = (await api.get("/orgs/acme/assistant", b.owner)).json()
        assert st["available"] is False
        assert "no longer allows" in st["reason"]
        r = await api.post(f"{CHAT}/conversations", b.owner, json={"question": "x"})
        assert r.status_code == 503
        assert (await api.request("PUT", ENDPOINT, b.owner, json=body)).status_code == 403
    rt = Runtime.create(off)
    try:
        async with rt.db.sessionmaker() as db:
            await set_tenant(db, b.org_id)
            with pytest.raises(providers.ProviderError, match="no longer allows"):
                await AssistantActivities(rt)._config(db, b.org_id)
            await db.rollback()
    finally:
        await rt.close()
    assert b.llm.requests == []

    # Removing it goes back to the instance's provider.
    r = await b.api.delete(ENDPOINT, b.owner)
    assert r.status_code == 204
    assert (await b.api.get(ENDPOINT, b.owner)).json()["configured"] is False
    st = (await b.api.get("/orgs/acme/assistant", b.owner)).json()
    assert (st["source"], st["model"]) == ("instance", "test-model")


async def test_build_and_plan_tools(b: B) -> None:
    build = uuid.uuid4()
    key = f"orgs/{b.org_id}/builds/{build}.log"
    path = b.settings.artifacts_dir / key
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("x" * 20_000 + "\nnpm ERR! missing script: start\ntoken=ghp_" + "a" * 36 + "\n")
    await b.db.execute(
        "INSERT INTO builds (id, org_id, project_id, status, trigger, root_directory, spec, "
        "image_ref, log_key, log_bytes, error) VALUES ($1, $2, $3, 'failed', 'manual', '', "
        "'{\"runtime\": \"node\", \"port\": 3000}', 'r/x:y', $4, 20100, 'npm failed')",
        build, b.org_id, b.project_id, key,
    )  # fmt: skip
    b.llm.script = [
        [("list_builds", {}), ("read_build_log", {}), ("list_plans", {}),
         ("read_build_log", {"build_id": str(uuid.uuid4())})],
        "The start script is missing.",
    ]  # fmt: skip
    r = await b.api.post(f"{CHAT}/conversations", b.owner, json={"question": "Why?"})
    assert r.status_code == 202, r.text
    for _ in range(300):
        conv = (await b.api.get(f"{CHAT}/conversations/{r.json()['id']}", b.owner)).json()
        if conv["turns"][0]["status"] in ("succeeded", "failed"):
            break
        await asyncio.sleep(0.1)
    calls: list[dict[str, Any]] = conv["turns"][0]["tool_calls"]
    assert [(c["name"], c["ok"]) for c in calls] == [
        ("list_builds", True), ("read_build_log", True), ("list_plans", True),
        ("read_build_log", False),
    ]  # fmt: skip
    assert calls[0]["summary"] == "1 builds, 1 failed"
    assert calls[2]["summary"] == "0 plans, 0 failed"
    assert "no such build" in calls[3]["summary"]
    results = [m["content"] for m in b.llm.requests[1]["messages"] if m["role"] == "tool"]
    assert "missing script: start" in results[1]  # the end of the log, not the start
    assert "ghp_" + "a" * 36 not in results[1]
    assert len(results[1]) < 7000
