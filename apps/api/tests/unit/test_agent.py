"""Deploy agent: simulated Docker Engine API, real Caddy, real HTTP through the proxy."""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import pytest

from nimbora.agent import policy
from nimbora.agent.app import create_agent_app
from nimbora.agent.caddy import base_config
from nimbora.core.config import Settings
from tests.conftest import client_for
from tests.helpers.caddy_process import CADDY, CaddyProcess, free_port, start_caddy, stop_caddy
from tests.helpers.fake_docker import FakeDocker, FakeDockerServer

pytestmark = pytest.mark.skipif(not CADDY, reason="needs a caddy binary (NIMBORA_TEST_CADDY)")

TOKEN = "agent-token-" + "x" * 32
ORG, OTHER_ORG = uuid.uuid4(), uuid.uuid4()
PROJECT, ENV = uuid.uuid4(), uuid.uuid4()
DIGEST_OK = "sha256:" + "a" * 64
DIGEST_ROOT = "sha256:" + "b" * 64
DIGEST_BROKEN = "sha256:" + "c" * 64
DIGEST_OK2 = "sha256:" + "d" * 64


def image(digest: str, org: uuid.UUID = ORG) -> str:
    return f"registry:5000/nimbora/{org}/{PROJECT}:build1@{digest}"


@dataclass
class A:
    client: httpx.AsyncClient
    docker: FakeDocker
    caddy: CaddyProcess
    port: int

    async def call(
        self, method: str, path: str, json: dict[str, Any] | None = None, token: str = TOKEN
    ) -> httpx.Response:
        return await self.client.request(
            method, path, json=json, headers={"authorization": f"Bearer {token}"}
        )

    async def deploy(
        self, digest: str = DIGEST_OK, deployment: uuid.UUID | None = None, org: uuid.UUID = ORG,
        env: dict[str, str] | None = None,
    ) -> httpx.Response:  # fmt: skip
        return await self.call(
            "POST",
            "/v1/deploy",
            {
                "org_id": str(org),
                "project_id": str(PROJECT),
                "environment_id": str(ENV),
                "deployment_id": str(deployment or uuid.uuid4()),
                "image": image(digest, org),
                "port": self.port,
                **({"env": env} if env is not None else {}),
            },
        )

    async def via_proxy(self, host: str) -> httpx.Response:
        async with httpx.AsyncClient() as c:
            return await c.get(self.caddy.proxy_url + "/", headers={"host": host})


@pytest.fixture
async def agent(tmp_path: Path) -> AsyncIterator[A]:
    caddy = await start_caddy(tmp_path)
    sock = str(tmp_path / "docker.sock")
    fake = FakeDocker(
        registry_auth={"username": "nimbora", "password": "reg-pass"},
        image_users={
            DIGEST_ROOT: "",
            DIGEST_OK: "nginx",
            DIGEST_OK2: "10001:10001",
            DIGEST_BROKEN: "app",
        },
        broken={DIGEST_BROKEN},
    )
    settings = Settings(
        _env_file=None,
        log_format="console",
        trusted_hosts=["test"],
        deploy_agent_token=TOKEN,
        agent_docker_socket=sock,
        agent_pull_registry="127.0.0.1:5000",
        agent_caddy_admin_url=caddy.admin_url,
        agent_dial_by="ip",
        agent_health_timeout_seconds=5,
        registry="registry:5000",
        registry_username="nimbora",
        registry_password="reg-pass",
        apps_domain="apps.localhost",
    )  # type: ignore[call-arg]
    try:
        async with (
            FakeDockerServer(fake, sock) as docker,
            client_for(create_agent_app(settings)) as client,
        ):
            yield A(client, docker, caddy, free_port())
    finally:
        await stop_caddy(caddy)


async def test_auth_is_required(agent: A) -> None:
    assert (await agent.client.get("/healthz")).status_code == 200
    assert (
        await agent.call("POST", "/v1/environments/x/prune", {}, token="wrong")
    ).status_code == 401
    assert (await agent.client.post("/v1/deploy", json={})).status_code == 401


def test_agent_refuses_to_start_without_a_strong_token() -> None:
    with pytest.raises(RuntimeError, match="NIMBORA_DEPLOY_AGENT_TOKEN"):
        create_agent_app(Settings(_env_file=None, deploy_agent_token="short"))  # type: ignore[call-arg]


async def test_deploy_creates_a_hardened_container(agent: A) -> None:
    r = await agent.deploy()
    assert r.status_code == 200, r.text
    name = r.json()["container"]
    assert policy.is_managed_name(name)
    # Pulled from the host-side registry address, by digest, with credentials.
    assert agent.docker.pulls == [(f"127.0.0.1:5000/nimbora/{ORG}/{PROJECT}", DIGEST_OK)]
    network = f"nimbora-org-{ORG}"
    assert agent.docker.networks[network] == {"nimbora-caddy", "nimbora-agent"}
    body = agent.docker.created_bodies[0]
    host = body["HostConfig"]
    assert body["Image"] == f"127.0.0.1:5000/nimbora/{ORG}/{PROJECT}@{DIGEST_OK}"
    assert host["Privileged"] is False
    assert host["CapDrop"] == ["ALL"]
    assert host["SecurityOpt"] == ["no-new-privileges:true"]
    assert host["Binds"] == [] and host["Mounts"] == [] and host["PortBindings"] == {}  # noqa: PT018
    assert host["NetworkMode"] == network
    assert host["Memory"] == 512 * 1024 * 1024
    assert host["PidsLimit"] == 512
    assert "PidMode" not in host
    assert "IpcMode" not in host
    assert body["Labels"]["nimbora.managed"] == "true"
    assert body["Env"] == [f"PORT={agent.port}"]


@pytest.mark.parametrize(
    ("img", "fragment"),
    [
        (f"registry:5000/nimbora/{ORG}/{PROJECT}:latest", "digest"),
        (image(DIGEST_OK, OTHER_ORG), "this organization"),
        (f"docker.io/library/nginx@{DIGEST_OK}", "this organization"),
        (f"registry:5000/nimbora/{ORG}/../../x@{DIGEST_OK}", "Unexpected image name"),
    ],
)
async def test_image_policy(agent: A, img: str, fragment: str) -> None:
    r = await agent.call(
        "POST",
        "/v1/deploy",
        {
            "org_id": str(ORG),
            "project_id": str(PROJECT),
            "environment_id": str(ENV),
            "deployment_id": str(uuid.uuid4()),
            "image": img,
            "port": 8080,
        },
    )
    assert r.status_code == 422
    assert fragment in r.json()["error"]
    assert agent.docker.created_bodies == []


async def test_root_images_are_refused(agent: A) -> None:
    r = await agent.deploy(DIGEST_ROOT)
    assert r.status_code == 422
    assert "runs as root" in r.json()["error"]
    assert agent.docker.containers == {}


async def test_unhealthy_app_is_removed(agent: A) -> None:
    r = await agent.deploy(DIGEST_BROKEN)
    assert r.status_code == 422
    assert "did not answer HTTP" in r.json()["error"]
    assert agent.docker.containers == {}


async def test_route_prune_and_teardown_through_real_caddy(agent: A) -> None:
    host = "production.web.acme.apps.localhost"
    assert (await agent.via_proxy(host)).status_code == 404

    first = (await agent.deploy()).json()["container"]
    r = await agent.call(
        "PUT",
        f"/v1/environments/{ENV}/route",
        {"org_id": str(ORG), "hostname": host, "container": first, "port": agent.port},
    )
    assert r.status_code == 200, r.text
    assert (await agent.via_proxy(host)).text == f"hello from {first}\n"

    second = (await agent.deploy(DIGEST_OK2)).json()["container"]
    await agent.call(
        "PUT",
        f"/v1/environments/{ENV}/route",
        {"org_id": str(ORG), "hostname": host, "container": second, "port": agent.port},
    )
    assert (await agent.via_proxy(host)).text == f"hello from {second}\n"

    pruned = await agent.call("POST", f"/v1/environments/{ENV}/prune", {"keep": second})
    assert pruned.json() == {"removed": 1}
    assert [c.name for c in agent.docker.containers.values()] == [second]

    assert (await agent.call("DELETE", f"/v1/environments/{ENV}")).json() == {"removed": 1}
    assert agent.docker.containers == {}
    missing = await agent.via_proxy(host)
    assert missing.status_code == 404
    assert "No app is deployed" in missing.text


async def test_route_rejects_foreign_or_unmanaged_targets(agent: A) -> None:
    name = (await agent.deploy()).json()["container"]
    ok_host = "production.web.acme.apps.localhost"
    for body in (
        {"org_id": str(ORG), "hostname": "evil.example.com", "container": name, "port": 8080},
        {
            "org_id": str(ORG),
            "hostname": "Bad_Host.apps.localhost",
            "container": name,
            "port": 8080,
        },
        {"org_id": str(OTHER_ORG), "hostname": ok_host, "container": name, "port": 8080},
        {"org_id": str(ORG), "hostname": ok_host, "container": "nimbora-caddy", "port": 2019},
    ):
        r = await agent.call("PUT", f"/v1/environments/{ENV}/route", body)
        assert r.status_code == 422, body
    assert (await agent.call("DELETE", "/v1/containers/nimbora-caddy")).status_code == 422


async def test_each_org_gets_its_own_network(agent: A) -> None:
    await agent.deploy()
    await agent.deploy(org=OTHER_ORG)
    assert {f"nimbora-org-{ORG}", f"nimbora-org-{OTHER_ORG}"} <= set(agent.docker.networks)
    nets = {c.body["HostConfig"]["NetworkMode"] for c in agent.docker.containers.values()}
    assert nets == {f"nimbora-org-{ORG}", f"nimbora-org-{OTHER_ORG}"}


async def test_retrying_a_deploy_is_idempotent(agent: A) -> None:
    dep = uuid.uuid4()
    assert (await agent.deploy(deployment=dep)).status_code == 200
    assert (await agent.deploy(deployment=dep)).status_code == 200
    assert len(agent.docker.containers) == 1


def test_policy_hostnames_and_users() -> None:
    s = Settings(_env_file=None, apps_domain="apps.example.com")  # type: ignore[call-arg]
    policy.check_hostname(s, "prod.web.acme.apps.example.com")
    for bad in (
        "apps.example.com",
        "x.apps.example.com.evil.io",
        "-x.apps.example.com",
        "a..b.apps.example.com",
    ):
        with pytest.raises(policy.PolicyError):
            policy.check_hostname(s, bad)
    for user in ("", "root", "0", "0:0", "root:root"):
        with pytest.raises(policy.PolicyError):
            policy.check_user(user)
    for user in ("node", "10001", "10001:10001", "nonroot"):
        policy.check_user(user)


def test_compose_caddy_config_matches_base_config() -> None:
    """deploy/compose/caddy/caddy.json is generated from base_config; keep the two in sync."""
    path = Path(__file__).parents[4] / "deploy" / "compose" / "caddy" / "caddy.json"
    expected = base_config("172.29.0.2:2019", ["172.29.0.2:2019"], ":8080", "apps")
    assert json.loads(path.read_text()) == expected


async def test_route_refuses_another_environments_container(agent: A) -> None:
    name = (await agent.deploy()).json()["container"]
    other_env = uuid.uuid4()
    r = await agent.call(
        "PUT",
        f"/v1/environments/{other_env}/route",
        {
            "org_id": str(ORG),
            "hostname": "staging.web.acme.apps.localhost",
            "container": name,
            "port": agent.port,
        },
    )
    assert r.status_code == 422


def test_container_names_are_valid_dns_labels() -> None:
    name = policy.container_name(uuid.uuid4())
    assert len(name) <= 63
    assert policy.is_managed_name(name)


async def test_app_variables_reach_the_container_and_port_wins(agent: A) -> None:
    r = await agent.deploy(env={"DATABASE_URL": "postgres://x", "API_KEY": "s3cret-value"})
    assert r.status_code == 200, r.text
    assert agent.docker.created_bodies[0]["Env"] == [
        "API_KEY=s3cret-value", "DATABASE_URL=postgres://x", f"PORT={agent.port}",
    ]  # fmt: skip


@pytest.mark.parametrize(
    ("env", "fragment"),
    [
        ({"PORT": "1"}, "cannot be overridden"),
        ({"NIMBORA_X": "1"}, "cannot be overridden"),
        ({"bad-name": "1"}, "UPPER_SNAKE_CASE"),
        ({"BIG": "v" * (32 * 1024 + 1)}, "larger than 32 KiB"),
    ],
)
async def test_agent_refuses_unsafe_variables(agent: A, env: dict[str, str], fragment: str) -> None:
    r = await agent.deploy(env=env)
    assert r.status_code == 422
    assert fragment in r.json()["error"]
    assert agent.docker.created_bodies == []


async def test_agent_validation_errors_never_echo_the_body(agent: A) -> None:
    r = await agent.call(
        "POST", "/v1/deploy",
        {"org_id": "nope", "image": "x", "port": 1, "env": {"API_KEY": "s3cret-value"}},
    )  # fmt: skip
    assert r.status_code == 422
    assert "s3cret-value" not in r.text
    assert r.json()["error"].startswith("Invalid request (")


async def test_logs_and_stats_of_an_environments_container(agent: A) -> None:
    name = (await agent.deploy()).json()["container"]
    body = {"org_id": str(ORG), "container": name, "since": 0, "tail": 100}
    r = await agent.call("POST", f"/v1/environments/{ENV}/logs", body)
    assert r.status_code == 200, r.text
    lines = r.json()["lines"]
    assert [(x["stream"], x["message"]) for x in lines[:2]] == [
        ("stdout", f"listening on :{agent.port}"),
        ("stderr", "warning: running with defaults"),
    ]
    assert all(x["time"].endswith("Z") for x in lines)
    assert any(x["message"].startswith("GET / HTTP/1.1") for x in lines)  # health check
    tail = await agent.call("POST", f"/v1/environments/{ENV}/logs", {**body, "tail": 1})
    assert len(tail.json()["lines"]) == 1
    later = await agent.call(
        "POST", f"/v1/environments/{ENV}/logs", {**body, "since": 4_000_000_000}
    )
    assert later.json()["lines"] == []

    s = await agent.call(
        "POST", f"/v1/environments/{ENV}/stats", {"org_id": str(ORG), "container": name}
    )
    assert s.status_code == 200, s.text
    usage = s.json()["usage"]
    assert usage["cpu_percent"] == 20.0  # 0.1 s of 2 s across 4 CPUs
    assert usage["memory_bytes"] == 52 * 1024 * 1024  # page cache excluded
    assert usage["pids"] == 7


async def test_logs_only_for_the_callers_own_containers(agent: A) -> None:
    name = (await agent.deploy()).json()["container"]
    for org, env, container in (
        (OTHER_ORG, ENV, name), (ORG, uuid.uuid4(), name), (ORG, ENV, "nimbora-caddy"),
        (ORG, ENV, "nimbora-app-" + "0" * 32),
    ):  # fmt: skip
        r = await agent.call(
            "POST", f"/v1/environments/{env}/logs",
            {"org_id": str(org), "container": container, "since": 0, "tail": 10},
        )  # fmt: skip
        assert r.status_code == 422, (org, env, container)
        assert r.json()["error"] == "Unknown container."
    big = await agent.call(
        "POST", f"/v1/environments/{ENV}/logs",
        {"org_id": str(ORG), "container": name, "since": 0, "tail": 999_999},
    )  # fmt: skip
    assert big.status_code == 422


def test_usage_handles_first_samples_and_cgroup_v1() -> None:
    assert policy.usage({})["cpu_percent"] is None
    v1 = policy.usage(
        {"memory_stats": {"usage": 100, "limit": 1000, "stats": {"total_inactive_file": 40}}}
    )
    assert (v1["memory_bytes"], v1["memory_limit_bytes"]) == (60, 1000)
