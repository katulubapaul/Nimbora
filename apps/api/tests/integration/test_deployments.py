"""Deployments end to end: API → Temporal → worker → deploy agent (HTTP) → simulated Docker + real
Caddy. Real Docker runs in the CI Compose job."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import asyncpg
import httpx
import pytest
import uvicorn
from temporalio.client import Client
from temporalio.testing import WorkflowEnvironment

from nimbora.agent.app import create_agent_app
from nimbora.core.config import Settings
from nimbora.core.runtime import Runtime
from nimbora.main import create_app
from nimbora.worker import build_worker
from tests.conftest import SettingsFactory, client_for
from tests.helpers.archives import targz
from tests.helpers.caddy_process import CADDY, CaddyProcess, free_port, start_caddy, stop_caddy
from tests.helpers.fake_docker import FakeDocker, FakeDockerServer
from tests.helpers.receivers import WebhookServer, wait_until
from tests.integration.conftest import Api, Databases

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not CADDY, reason="needs caddy (NIMBORA_TEST_CADDY)"),
]

FAKE_BUILDCTL = str(Path(__file__).resolve().parents[1] / "helpers" / "fake_buildctl.py")
AGENT_TOKEN = "agent-token-" + "y" * 32


@dataclass
class D:
    api: Api
    temporal: Client
    docker: FakeDocker
    caddy: CaddyProcess
    settings: Settings
    owner: str
    org_id: str

    async def wait(self, workflow_id: str) -> Any:
        return await asyncio.wait_for(self.temporal.get_workflow_handle(workflow_id).result(), 60)

    async def via_proxy(self, host: str) -> httpx.Response:
        async with httpx.AsyncClient() as c:
            return await c.get(self.caddy.proxy_url + "/", headers={"host": host})


@pytest.fixture
async def d(
    make_settings: SettingsFactory, databases: Databases, redis_url: str, clean_state: None,
    temporal_env: WorkflowEnvironment, tmp_path: Path,
) -> AsyncIterator[D]:  # fmt: skip
    caddy = await start_caddy(tmp_path)
    sock = str(tmp_path / "docker.sock")
    fake = FakeDocker(registry_auth={"username": "nimbora", "password": "reg-pass"})
    agent_port = free_port()
    common: dict[str, Any] = {
        "registry": "registry:5000", "registry_insecure": True,
        "registry_username": "nimbora", "registry_password": "reg-pass",
        "deploy_agent_token": AGENT_TOKEN, "apps_domain": "apps.localhost", "apps_url_port": 8080,
        "webhook_allow_private_networks": True,  # alert tests deliver to a loopback receiver
    }  # fmt: skip
    agent_settings = make_settings(
        **common, agent_docker_socket=sock, agent_pull_registry="127.0.0.1:5000",
        agent_caddy_admin_url=caddy.admin_url, agent_dial_by="ip", agent_health_timeout_seconds=5,
    )  # fmt: skip
    settings = make_settings(
        **common,
        database_url=databases.app_url, redis_url=redis_url,
        temporal_address=temporal_env.client.service_client.config.target_host,
        temporal_task_queue=f"test-{uuid.uuid4().hex[:8]}",
        artifacts_dir=tmp_path / "artifacts", build_work_dir=tmp_path,
        buildkit_addr=f"unix://{tmp_path}/buildkitd.sock", buildctl_path=FAKE_BUILDCTL,
        deploy_agent_url=f"http://127.0.0.1:{agent_port}",
    )  # fmt: skip
    agent_server = uvicorn.Server(
        uvicorn.Config(
            create_agent_app(agent_settings), host="127.0.0.1", port=agent_port, log_level="warning"
        )
    )
    runtime = Runtime.create(settings)
    try:
        async with FakeDockerServer(fake, sock) as docker:
            task = asyncio.create_task(agent_server.serve())
            while not agent_server.started:  # noqa: ASYNC110
                await asyncio.sleep(0.01)
            async with (
                build_worker(temporal_env.client, runtime),
                client_for(create_app(settings)) as client,
            ):
                api = Api(client)
                owner = await api.signup("owner@example.com")
                org = await api.create_org(owner, "acme")
                await api.post("/orgs/acme/projects", owner, json={"slug": "web", "name": "Web"})
                for name, protected in (("production", False), ("live", True)):
                    await api.post(
                        "/orgs/acme/projects/web/environments",
                        owner,
                        json={"name": name, "kind": "production", "protected": protected},
                    )
                yield D(api, temporal_env.client, docker, caddy, settings, owner, org["id"])
            agent_server.should_exit = True
            await task
    finally:
        await runtime.close()
        await stop_caddy(caddy)


async def build(d: D, marker: str) -> dict[str, Any]:
    """A succeeded build of a Dockerfile app (the stand-in buildctl derives distinct digests).

    The app listens on a free port: this sandbox already has a listener on 8080, the port a
    static-runtime release would use, and the simulated containers share the host's loopback.
    """
    files = {"index.html": f"<h1>{marker}</h1>", "Dockerfile": "FROM scratch\nCOPY index.html /\n"}
    await d.api.post(
        "/orgs/acme/projects/web/source/upload", d.owner, files={"file": ("s.tgz", targz(files))}
    )
    det = (await d.api.post("/orgs/acme/projects/web/detections", d.owner)).json()
    await d.wait(f"detect-{det['id']}")
    await d.api.request("PUT", f"/orgs/acme/projects/web/detections/{det['id']}/confirmed-spec", d.owner,
                        json={"runtime": "docker", "dockerfile": "Dockerfile", "port": APP_PORT})  # fmt: skip
    b = (await d.api.post("/orgs/acme/projects/web/builds", d.owner)).json()
    await d.wait(f"build-{b['id']}")
    out: dict[str, Any] = (
        await d.api.get(f"/orgs/acme/projects/web/builds/{b['id']}", d.owner)
    ).json()
    assert out["status"] == "succeeded", out
    return out


async def deploy(d: D, env: str, token: str | None = None, **body: str) -> httpx.Response:
    return await d.api.post(
        f"/orgs/acme/projects/web/environments/{env}/deployments", token or d.owner, json=body
    )


async def status(d: D, env: str) -> dict[str, Any]:
    data: dict[str, Any] = (
        await d.api.get(f"/orgs/acme/projects/web/environments/{env}/status", d.owner)
    ).json()
    return data


HOST = "production.web.acme.apps.localhost"
APP_PORT = free_port()


async def test_deploy_redeploy_and_rollback(d: D, owner_db: asyncpg.Connection) -> None:
    s = await status(d, "production")
    assert s["url"] == f"http://{HOST}:8080/"
    assert s["live_release"] is None

    b1 = await build(d, "one")
    r = await deploy(d, "production", build_id=b1["id"])
    assert r.status_code == 202, r.text
    dep1 = r.json()
    assert (dep1["status"], dep1["kind"], dep1["release_version"]) == ("queued", "deploy", 1)
    assert await d.wait(f"deploy-{dep1['id']}") == "succeeded"
    s = await status(d, "production")
    assert s["live_release"]["version"] == 1
    assert s["live_release"]["image_digest"] == b1["image_digest"]
    first = await d.via_proxy(HOST)
    assert first.status_code == 200
    assert first.text.startswith("hello from nimbora-app-")

    b2 = await build(d, "two")
    dep2 = (await deploy(d, "production", build_id=b2["id"])).json()
    assert await d.wait(f"deploy-{dep2['id']}") == "succeeded"
    second = await d.via_proxy(HOST)
    assert second.text != first.text
    assert len(d.docker.containers) == 1  # old container pruned

    releases = (
        await d.api.get("/orgs/acme/projects/web/environments/production/releases", d.owner)
    ).json()["items"]
    assert [r["version"] for r in releases] == [2, 1]
    rb = (await deploy(d, "production", release_id=releases[1]["id"])).json()
    assert (rb["kind"], rb["release_version"]) == ("rollback", 1)
    assert await d.wait(f"deploy-{rb['id']}") == "succeeded"
    s = await status(d, "production")
    assert s["live_release"]["version"] == 1
    assert (await d.via_proxy(HOST)).status_code == 200
    assert (
        await owner_db.fetchval("SELECT count(*) FROM releases") == 2
    )  # rollback creates no release
    actions = {r["action"] for r in await owner_db.fetch("SELECT action FROM audit_events")}
    assert {"deployment.deploy", "deployment.rollback"} <= actions


async def test_failed_deploy_keeps_previous_release(d: D) -> None:
    b1 = await build(d, "good")
    dep = (await deploy(d, "production", build_id=b1["id"])).json()
    await d.wait(f"deploy-{dep['id']}")
    serving = (await d.via_proxy(HOST)).text

    b2 = await build(d, "root-image")
    d.docker.image_users[b2["image_digest"]] = ""  # this image would run as root
    bad = (await deploy(d, "production", build_id=b2["id"])).json()
    assert await d.wait(f"deploy-{bad['id']}") == "failed"
    got = (
        await d.api.get(
            f"/orgs/acme/projects/web/environments/production/deployments/{bad['id']}", d.owner
        )
    ).json()
    assert "runs as root" in got["error"]
    s = await status(d, "production")
    assert s["live_release"]["version"] == 1
    assert (await d.via_proxy(HOST)).text == serving


async def test_protected_environment_needs_another_admin(
    d: D, owner_db: asyncpg.Connection
) -> None:
    b = await build(d, "x")
    pending = (await deploy(d, "live", build_id=b["id"])).json()
    assert pending["status"] == "pending_approval"
    assert (await deploy(d, "live", build_id=b["id"])).status_code == 409  # one at a time
    url = f"/orgs/acme/projects/web/environments/live/deployments/{pending['id']}"
    assert (await d.api.post(f"{url}/approve", d.owner)).status_code == 403  # own deployment
    dev = await d.api.add_member(d.owner, "acme", "dev@example.com", "developer")
    assert (await d.api.post(f"{url}/approve", dev)).status_code == 403
    admin = await d.api.add_member(d.owner, "acme", "admin@example.com", "admin")
    approved = await d.api.post(f"{url}/approve", admin)
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "queued"
    assert await d.wait(f"deploy-{pending['id']}") == "succeeded"
    assert (await d.api.post(f"{url}/approve", admin)).status_code == 409

    second = (
        await deploy(d, "live", release_id=(await status(d, "live"))["live_release"]["id"])
    ).json()
    rejected = await d.api.post(
        f"/orgs/acme/projects/web/environments/live/deployments/{second['id']}/reject", admin
    )
    assert rejected.json()["status"] == "rejected"
    actions = {r["action"] for r in await owner_db.fetch("SELECT action FROM audit_events")}
    assert {"deployment.approve", "deployment.reject"} <= actions


async def test_tokens_can_deploy_but_not_approve(d: D) -> None:
    created = await d.api.post(
        "/orgs/acme/tokens", d.owner, json={"name": "ci", "scopes": ["deployment:approve"]}
    )
    assert created.status_code == 403
    token = (
        await d.api.post(
            "/orgs/acme/tokens",
            d.owner,
            json={"name": "ci", "scopes": ["deployment:write", "environment:read"]},
        )
    ).json()["token"]
    b = await build(d, "t")
    r = await deploy(d, "production", token=token, build_id=b["id"])
    assert r.status_code == 202
    await d.wait(f"deploy-{r.json()['id']}")


async def test_deleting_an_environment_tears_it_down(d: D) -> None:
    b = await build(d, "gone")
    dep = (await deploy(d, "production", build_id=b["id"])).json()
    await d.wait(f"deploy-{dep['id']}")
    assert (await d.via_proxy(HOST)).status_code == 200
    assert (
        await d.api.delete("/orgs/acme/projects/web/environments/production", d.owner)
    ).status_code == 204
    for _ in range(100):
        if not d.docker.containers:
            break
        await asyncio.sleep(0.1)
    assert d.docker.containers == {}
    assert (await d.via_proxy(HOST)).status_code == 404


async def test_validation_and_isolation(d: D) -> None:
    assert (await deploy(d, "production", build_id=str(uuid.uuid4()))).status_code == 404
    assert (
        await d.api.post(
            "/orgs/acme/projects/web/environments/production/deployments", d.owner, json={}
        )
    ).status_code == 422
    stranger = await d.api.signup("stranger@example.com")
    assert (
        await d.api.get("/orgs/acme/projects/web/environments/production/status", stranger)
    ).status_code == 404
    assert json.dumps(await status(d, "production"))


async def test_deployments_not_configured(
    make_settings: SettingsFactory, databases: Databases, redis_url: str, clean_state: None
) -> None:
    async with client_for(
        create_app(make_settings(database_url=databases.app_url, redis_url=redis_url))
    ) as client:
        api = Api(client)
        owner = await api.signup("o@example.com")
        await api.create_org(owner, "acme")
        await api.post("/orgs/acme/projects", owner, json={"slug": "web", "name": "Web"})
        await api.post(
            "/orgs/acme/projects/web/environments",
            owner,
            json={"name": "production", "kind": "production"},
        )
        s = (await api.get("/orgs/acme/projects/web/environments/production/status", owner)).json()
        assert s["deployments_enabled"] is False
        r = await api.post(
            "/orgs/acme/projects/web/environments/production/deployments",
            owner,
            json={"build_id": str(uuid.uuid4())},
        )
        assert r.status_code == 503


async def test_variables_and_secrets_reach_the_container(
    d: D, owner_db: asyncpg.Connection
) -> None:
    vars_url = "/orgs/acme/projects/web/environments/production/variables"
    for name, value, secret in (("GREETING", "hello", False), ("API_KEY", "s3cret-xyz", True)):
        r = await d.api.request(
            "PUT", f"{vars_url}/{name}", d.owner, json={"value": value, "secret": secret}
        )
        assert r.status_code == 200, r.text
    b = await build(d, "vars")
    dep = (await deploy(d, "production", build_id=b["id"])).json()
    assert await d.wait(f"deploy-{dep['id']}") == "succeeded"
    env = d.docker.created_bodies[-1]["Env"]
    assert env == ["API_KEY=s3cret-xyz", "GREETING=hello", f"PORT={APP_PORT}"]

    # Changes apply on the next deployment, not to the running container.
    await d.api.delete(f"{vars_url}/GREETING", d.owner)
    assert d.docker.created_bodies[-1]["Env"] == env
    dep2 = (await deploy(d, "production", build_id=b["id"])).json()
    assert await d.wait(f"deploy-{dep2['id']}") == "succeeded"
    assert d.docker.created_bodies[-1]["Env"] == ["API_KEY=s3cret-xyz", f"PORT={APP_PORT}"]

    # The secret never lands in Nimbora's own records of the deployment.
    rows = await owner_db.fetch("SELECT row_to_json(d)::text AS j FROM deployments d")
    events = await owner_db.fetch("SELECT metadata::text AS m FROM audit_events")
    assert all("s3cret-xyz" not in r["j"] for r in rows)
    assert all("s3cret-xyz" not in e["m"] for e in events)


async def test_undecryptable_secrets_fail_the_deployment_clearly(
    d: D, owner_db: asyncpg.Connection
) -> None:
    vars_url = "/orgs/acme/projects/web/environments/production/variables"
    await d.api.request(
        "PUT", f"{vars_url}/API_KEY", d.owner, json={"value": "s3cret", "secret": True}
    )
    await owner_db.execute("UPDATE org_data_keys SET kek_id = '0000000000000000'")
    b = await build(d, "bad-key")
    dep = (await deploy(d, "production", build_id=b["id"])).json()
    assert await d.wait(f"deploy-{dep['id']}") == "failed"
    got = (
        await d.api.get(
            f"/orgs/acme/projects/web/environments/production/deployments/{dep['id']}", d.owner
        )
    ).json()
    assert "different NIMBORA_SECRETS_KEY" in got["error"]
    assert d.docker.created_bodies == []


async def test_logs_and_metrics_of_a_local_app(d: D) -> None:
    env = "/orgs/acme/projects/web/environments/production"
    none = (await d.api.get(f"{env}/logs", d.owner)).json()
    assert (none["available"], none["reason"]) == (False, "Nothing is deployed here yet.")
    b = await build(d, "logs")
    dep = (await deploy(d, "production", build_id=b["id"])).json()
    assert await d.wait(f"deploy-{dep['id']}") == "succeeded"
    await d.via_proxy(HOST)

    r = await d.api.get(f"{env}/logs", d.owner)
    assert r.status_code == 200, r.text
    got = r.json()
    assert (got["source"], got["available"]) == ("docker", True)
    messages = [x["message"] for x in got["lines"]]
    assert messages[0] == f"listening on :{APP_PORT}"
    assert {x["stream"] for x in got["lines"]} == {"stdout", "stderr"}
    found = (await d.api.get(f"{env}/logs", d.owner, params={"search": "WARNING"})).json()
    assert [x["message"] for x in found["lines"]] == ["warning: running with defaults"]
    few = (await d.api.get(f"{env}/logs", d.owner, params={"limit": 1})).json()
    assert len(few["lines"]) == 1 and few["truncated"] is True  # noqa: PT018
    bad = await d.api.get(f"{env}/logs", d.owner, params={"range": "5y"})
    assert bad.status_code == 422
    quoted = await d.api.get(f"{env}/logs", d.owner, params={"search": 'a"b'})
    assert quoted.status_code == 422

    m = (await d.api.get(f"{env}/metrics", d.owner)).json()
    assert (m["source"], m["available"], m["series"]) == ("docker", True, [])
    assert m["current"]["cpu_percent"] == 20.0
    assert m["current"]["memory_limit_bytes"] == d.settings.app_memory_mb * 1024 * 1024

    viewer = await d.api.add_member(d.owner, "acme", "viewer@example.com", "viewer")
    assert (await d.api.get(f"{env}/logs", viewer)).status_code == 403  # logs: developers and up
    assert (await d.api.get(f"{env}/metrics", viewer)).status_code == 200
    stranger = await d.api.signup("stranger@example.com")
    assert (await d.api.get(f"{env}/logs", stranger)).status_code == 404
    # Results go through the artifact store and are removed after reading.
    left = list((d.settings.artifacts_dir / "orgs").glob("*/observe/*"))
    assert left == []


async def run_alert_checks(d: D) -> int:
    fired: int = await d.temporal.execute_workflow(
        "CheckAllAlerts",
        id=f"alerts-{uuid.uuid4().hex[:8]}",
        task_queue=d.settings.temporal_task_queue,
    )
    return fired


async def test_alerts_on_a_local_app(d: D, owner_db: asyncpg.Connection) -> None:
    alerts = "/orgs/acme/projects/web/environments/production/alerts"
    async with WebhookServer() as hook:
        ch = (
            await d.api.post(
                "/orgs/acme/notification-channels", d.owner,
                json={"kind": "webhook", "name": "Ops", "url": hook.url},
            )
        ).json()  # fmt: skip
        cid = ch["channel"]["id"]
        busy = (await d.api.post(alerts, d.owner, json={
            "name": "Busy", "metric": "cpu", "threshold": 10, "duration_minutes": 2,
            "channel_ids": [cid]})).json()  # fmt: skip
        down = (await d.api.post(alerts, d.owner, json={
            "name": "Down", "metric": "down", "duration_minutes": 1, "channel_ids": [cid]})).json()  # fmt: skip

        assert await run_alert_checks(d) == 0  # nothing deployed: not checked
        got = (await d.api.get(alerts, d.owner)).json()
        assert {r["last_error"] for r in got["rules"]} == {"Nothing is deployed yet."}

        b = await build(d, "alerts")
        dep = (await deploy(d, "production", build_id=b["id"])).json()
        assert await d.wait(f"deploy-{dep['id']}") == "succeeded"

        # CPU is over the threshold (the simulated Docker reports 20 % of one core), but a
        # local sample must stay over it for the whole duration before the rule fires.
        assert await run_alert_checks(d) == 0
        rules = {r["name"]: r for r in (await d.api.get(alerts, d.owner)).json()["rules"]}
        assert (rules["Busy"]["state"], rules["Busy"]["last_value"]) == ("ok", 20.0)
        assert (rules["Down"]["state"], rules["Down"]["last_value"]) == ("ok", 0.0)
        await owner_db.execute(
            "UPDATE alert_rules SET breach_since = now() - interval '3 minutes' WHERE id = $1",
            uuid.UUID(busy["id"]),
        )
        assert await run_alert_checks(d) == 1
        await wait_until(lambda: len(hook.hooks) == 1)
        sent = hook.hooks[0].json()
        assert sent["event"]["state"] == "firing"
        assert sent["event"]["rule"] == "Busy"
        assert sent["text"].startswith("Firing: Busy on web/production: CPU above 10")
        assert hook.hooks[0].headers["x-nimbora-signature"].startswith("sha256=")
        assert await run_alert_checks(d) == 0  # still firing: no second notification

        # The container disappears: "down" fires after its duration.
        d.docker.containers.clear()
        assert await run_alert_checks(d) == 0
        await owner_db.execute(
            "UPDATE alert_rules SET breach_since = now() - interval '2 minutes' WHERE id = $1",
            uuid.UUID(down["id"]),
        )
        assert await run_alert_checks(d) == 1
        await wait_until(lambda: len(hook.hooks) == 2)
        assert hook.hooks[1].json()["event"]["rule"] == "Down"

        got = (await d.api.get(alerts, d.owner)).json()
        assert [e["rule_name"] for e in got["events"]] == ["Down", "Busy"]
        assert all(x["ok"] for e in got["events"] for x in e["deliveries"])

        # Raising the threshold resolves "Busy"... once there is a sample again.
        await d.api.patch(f"{alerts}/{busy['id']}", d.owner, json={"threshold": 50})
        dep2 = (await deploy(d, "production", build_id=b["id"])).json()
        assert await d.wait(f"deploy-{dep2['id']}") == "succeeded"
        assert await run_alert_checks(d) == 2  # Busy resolved (20 < 50), Down resolved
        await wait_until(lambda: len(hook.hooks) == 4)
        assert {h.json()["event"]["state"] for h in hook.hooks[2:]} == {"resolved"}

        # Test button.
        r = await d.api.post(f"/orgs/acme/notification-channels/{cid}/tests", d.owner)
        assert r.json() == {"ok": True, "error": None}
        assert hook.hooks[-1].json()["event"]["state"] == "test"
        hook.status = 500
        r = await d.api.post(f"/orgs/acme/notification-channels/{cid}/tests", d.owner)
        assert r.json() == {"ok": False, "error": "The webhook answered HTTP 500."}
        listed = (await d.api.get("/orgs/acme/notification-channels", d.owner)).json()
        assert listed["channels"][0]["last_error"] == "The webhook answered HTTP 500."
