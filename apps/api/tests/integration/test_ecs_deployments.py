"""Phase 4c end to end: environments on ECS Fargate.

Real OpenTofu and the AWS provider create the network (with a load balancer) and the service
stack in moto. Deployments copy images from a real registry (distribution, htpasswd auth) into
moto's ECR, register task definitions, and update the service through boto3. moto never starts
tasks, so a small controller plays ECS's rollout: it marks each new deployment COMPLETED, or
FAILED with the circuit breaker's rollback to the previous revision.

Needs NIMBORA_TEST_TOFU, NIMBORA_TEST_TOFU_MIRROR, and NIMBORA_TEST_REGISTRY.
"""

from __future__ import annotations

import asyncio
import json
import os
import threading
import uuid
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import asyncpg
import boto3
import httpx
import pytest
from moto.server import ThreadedMotoServer
from temporalio.testing import WorkflowEnvironment

from nimbora.core.runtime import Runtime
from nimbora.main import create_app
from nimbora.modules.providers.aws.templates import state_bucket_name
from nimbora.worker import build_worker
from tests.conftest import SettingsFactory, client_for
from tests.helpers import oci
from tests.helpers.caddy_process import free_port
from tests.helpers.registry_process import (
    PASSWORD,
    REGISTRY,
    USER,
    RegistryProcess,
    start_registry,
    stop_registry,
)
from tests.integration.conftest import Api, Databases

TOFU = os.environ.get("NIMBORA_TEST_TOFU")
MIRROR = os.environ.get("NIMBORA_TEST_TOFU_MIRROR")
PLUGIN_CACHE = os.environ.get("NIMBORA_TEST_TOFU_PLUGIN_CACHE")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not (TOFU and MIRROR and REGISTRY),
        reason="needs NIMBORA_TEST_TOFU, NIMBORA_TEST_TOFU_MIRROR, NIMBORA_TEST_REGISTRY",
    ),
]

ACCOUNT, REGION = "123456789012", "eu-west-1"
ROLE = f"arn:aws:iam::{ACCOUNT}:role/NimboraAccess-test"
ENV_URL = "/orgs/acme/projects/web/environments/production"
DONE = ("no_changes", "awaiting_approval", "applied", "failed", "rejected", "discarded", "expired")


@dataclass
class Rollouts:
    """Plays ECS rollouts inside moto (same process): COMPLETED or FAILED with rollback."""

    outcome: str = "COMPLETED"
    seen: set[str] = field(default_factory=set)
    stop: threading.Event = field(default_factory=threading.Event)

    def run(self) -> None:
        from moto.ecs.models import ecs_backends

        while not self.stop.wait(0.1):
            backend = ecs_backends[ACCOUNT][REGION]
            for svc in list(backend.services.values()):
                current = svc.task_definition
                if not current or current in self.seen or not svc.deployments:
                    continue
                previous = svc.deployments[0]
                if previous.get("taskDefinition") == current:
                    continue
                self.seen.add(current)
                new = {
                    **previous,
                    "id": f"ecs-svc/{uuid.uuid4().hex[:12]}",
                    "taskDefinition": current,
                }
                if self.outcome == "COMPLETED":
                    svc.deployments = [{**new, "status": "PRIMARY", "rolloutState": "COMPLETED"}]
                else:  # circuit breaker: the new deployment fails, ECS returns to the previous one
                    svc.deployments = [
                        {**new, "status": "ACTIVE", "rolloutState": "FAILED",
                         "rolloutStateReason": "ECS deployment circuit breaker: tasks failed to start."},
                        {**previous, "status": "PRIMARY", "rolloutState": "COMPLETED"},
                    ]  # fmt: skip
                    svc.task_definition = previous.get("taskDefinition")
                    self.seen.add(svc.task_definition)


@pytest.fixture(scope="module")
def moto_url() -> Iterator[str]:
    port = free_port()
    server = ThreadedMotoServer(ip_address="127.0.0.1", port=port, verbose=False)
    server.start()
    yield f"http://127.0.0.1:{port}"
    server.stop()


def aws(moto_url: str, service: str) -> Any:
    return boto3.client(
        service, endpoint_url=moto_url, region_name=REGION, aws_access_key_id="testing",
        aws_secret_access_key="testing",
    )  # fmt: skip


@dataclass
class E:
    api: Api
    owner: str
    org_id: str
    project_id: str
    connection_id: str
    registry: RegistryProcess
    moto: str
    db: asyncpg.Connection
    rollouts: Rollouts

    async def settle(self, plan_id: str, until: tuple[str, ...] = DONE) -> dict[str, Any]:
        for _ in range(3000):
            got: dict[str, Any] = (
                await self.api.get(f"/orgs/acme/infra/plans/{plan_id}", self.owner)
            ).json()
            if got["status"] in until:
                return got
            await asyncio.sleep(0.1)
        raise AssertionError(f"plan stuck in {got['status']}")

    async def run_plan(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        r = await self.api.post(path, self.owner, json=body)
        assert r.status_code == 202, r.text
        plan = await self.settle(r.json()["id"])
        assert plan["status"] == "awaiting_approval", plan
        ok = await self.api.post(
            f"/orgs/acme/infra/plans/{plan['id']}/approve", self.owner,
            json={"confirm": plan["stack_name"]},
        )  # fmt: skip
        assert ok.status_code == 200, ok.text
        done = await self.settle(plan["id"], ("applied", "failed"))
        log = (await self.api.get(f"/orgs/acme/infra/plans/{plan['id']}/log", self.owner)).json()
        assert done["status"] == "applied", log["content"][-3000:]
        return done

    async def build(self, *, marker: str, user: str = "10001", as_index: bool = False) -> str:
        """A succeeded build whose image is really in the registry (built here, not by BuildKit)."""
        repo = f"nimbora/{self.org_id}/{self.project_id}"
        build_id = uuid.uuid4()
        digest = await asyncio.to_thread(
            oci.push_image, self.registry.url, (USER, PASSWORD), repo, build_id.hex,
            user=user, marker=marker, as_index=as_index, layer_bytes=300_000,
        )  # fmt: skip
        await self.db.execute(
            "INSERT INTO builds (id, org_id, project_id, status, trigger, root_directory, spec, "
            "image_ref, image_digest, log_key, log_bytes) VALUES ($1, $2, $3, 'succeeded', "
            "'manual', '', $4, $5, $6, 'unused', 0)",
            build_id, uuid.UUID(self.org_id), uuid.UUID(self.project_id),
            json.dumps({"runtime": "docker", "port": 8080}),
            f"{self.registry.host}/{repo}:{build_id.hex}", digest,
        )  # fmt: skip
        return str(build_id)

    async def deploy(self, **body: str) -> dict[str, Any]:
        r = await self.api.post(f"{ENV_URL}/deployments", self.owner, json=body)
        assert r.status_code == 202, r.text
        dep_id = r.json()["id"]
        for _ in range(1200):
            got: dict[str, Any] = (
                await self.api.get(f"{ENV_URL}/deployments/{dep_id}", self.owner)
            ).json()
            if got["status"] in ("succeeded", "failed"):
                return got
            await asyncio.sleep(0.1)
        raise AssertionError("deployment did not finish")

    async def status(self) -> dict[str, Any]:
        data: dict[str, Any] = (await self.api.get(f"{ENV_URL}/status", self.owner)).json()
        return data


@pytest.fixture
async def e(
    make_settings: SettingsFactory,
    databases: Databases,
    redis_url: str,
    clean_state: None,
    temporal_env: WorkflowEnvironment,
    owner_db: asyncpg.Connection,
    moto_url: str,
    tmp_path: Path,
    tmp_path_factory: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[E]:
    for key, value in {
        "AWS_ACCESS_KEY_ID": "testing", "AWS_SECRET_ACCESS_KEY": "testing",
        "AWS_SHARED_CREDENTIALS_FILE": os.devnull, "AWS_CONFIG_FILE": os.devnull,
        "AWS_EC2_METADATA_DISABLED": "true",
    }.items():  # fmt: skip
        monkeypatch.setenv(key, value)
    async with httpx.AsyncClient() as http:
        (await http.post(f"{moto_url}/moto-api/reset")).raise_for_status()
    (tmp_path / "registry").mkdir()
    registry = await start_registry(tmp_path / "registry")
    rollouts = Rollouts()
    controller = threading.Thread(target=rollouts.run, daemon=True)
    controller.start()
    settings = make_settings(
        database_url=databases.app_url, redis_url=redis_url,
        temporal_address=temporal_env.client.service_client.config.target_host,
        temporal_task_queue=f"test-{uuid.uuid4().hex[:8]}",
        artifacts_dir=tmp_path / "artifacts",
        registry=registry.host, registry_insecure=True, registry_username=USER,
        registry_password=PASSWORD,
        aws_principal_arn="arn:aws:iam::111111111111:role/nimbora-worker",
        aws_endpoint_url=moto_url, tofu_path=TOFU, tofu_mirror_dir=Path(MIRROR or "/nonexistent"),
        tofu_plugin_cache_dir=Path(PLUGIN_CACHE) if PLUGIN_CACHE else tmp_path_factory.getbasetemp() / "tofu-cache",
        infra_work_dir=tmp_path / "infra-work",
        ecs_poll_seconds=0.2, ecs_rollout_timeout_seconds=60,
    )  # fmt: skip
    runtime = Runtime.create(settings)
    try:
        async with (
            build_worker(temporal_env.client, runtime),
            client_for(create_app(settings)) as client,
        ):
            api = Api(client)
            owner = await api.signup("owner@example.com")
            org = await api.create_org(owner, "acme")
            project = (
                await api.post("/orgs/acme/projects", owner, json={"slug": "web", "name": "Web"})
            ).json()
            await api.post(
                "/orgs/acme/projects/web/environments",
                owner,
                json={"name": "production", "kind": "production"},
            )
            r = await api.post(
                "/orgs/acme/cloud/connections",
                owner,
                json={"name": "prod", "default_region": REGION},
            )
            cid = r.json()["id"]
            await api.patch(f"/orgs/acme/cloud/connections/{cid}", owner, json={"role_arn": ROLE})
            # Verification is covered with the simulated STS; moto does not evaluate trust policies.
            await owner_db.execute(
                "UPDATE cloud_connections SET status = 'verified', template_version = '4c-1', "
                "verified_at = now() WHERE id = $1",
                uuid.UUID(cid),
            )
            await asyncio.to_thread(
                aws(moto_url, "s3").create_bucket, Bucket=state_bucket_name(ACCOUNT, uuid.UUID(cid)),
                CreateBucketConfiguration={"LocationConstraint": REGION},
            )  # fmt: skip
            env = E(
                api, owner, org["id"], project["id"], cid, registry, moto_url, owner_db, rollouts
            )
            await env.run_plan(
                "/orgs/acme/infra/network-plans",
                {"connection_id": cid, "region": REGION, "load_balancer": True},
            )
            yield env
    finally:
        rollouts.stop.set()
        await runtime.close()
        await stop_registry(registry)


async def run_on_aws(e: E) -> dict[str, Any]:
    return await e.run_plan(
        "/orgs/acme/infra/service-plans",
        {
            "connection_id": e.connection_id,
            "region": REGION,
            "project": "web",
            "environment": "production",
        },
    )


async def test_deploy_redeploy_failed_rollout_and_rollback(e: E) -> None:
    assert (await e.status())["target"] == "local"
    plan = await run_on_aws(e)
    assert plan["stack_name"] == "service-web-production"
    s = await e.status()
    assert (s["target"], s["target_region"], s["deployments_enabled"]) == ("aws", REGION, True)
    assert s["url"].startswith("http://")
    assert s["url"].endswith(".elb.amazonaws.com:10001/")

    b1 = await e.build(marker="one", as_index=True)
    d1 = await e.deploy(build_id=b1)
    assert d1["status"] == "succeeded", d1
    s = await e.status()
    assert s["live_release"]["version"] == 1

    ecr, ecs = aws(e.moto, "ecr"), aws(e.moto, "ecs")
    stack = (await e.api.get(f"/orgs/acme/infra/stacks/{s['target_stack_id']}", e.owner)).json()
    repo = stack["outputs"]["repository_name"]
    images = (await asyncio.to_thread(ecr.describe_images, repositoryName=repo))["imageDetails"]
    # The index (the release's digest, tagged) and its linux/amd64 manifest (untagged).
    assert len(images) == 2
    [image] = [i for i in images if i["imageDigest"] == s["live_release"]["image_digest"]]
    assert image["imageTags"] == ["r1"]

    svc = (
        await asyncio.to_thread(
            ecs.describe_services,
            cluster=stack["spec"]["cluster_arn"],
            services=[stack["outputs"]["service_name"]],
        )
    )["services"][0]
    td = (
        await asyncio.to_thread(ecs.describe_task_definition, taskDefinition=svc["taskDefinition"])
    )["taskDefinition"]
    [container] = td["containerDefinitions"]
    assert container["image"] == f"{stack['outputs']['repository_url']}@{image['imageDigest']}"
    assert td["executionRoleArn"].endswith(
        f":role/NimboraTaskExecution-{uuid.UUID(e.connection_id).hex[:12]}"
    )
    assert "taskRoleArn" not in td or not td["taskRoleArn"]  # apps get no AWS permissions
    assert container["portMappings"][0]["containerPort"] == 8080
    assert (
        container["logConfiguration"]["options"]["awslogs-group"] == stack["outputs"]["log_group"]
    )
    assert svc["desiredCount"] == 1

    # A rollout ECS rolls back: the deployment fails, the previous release keeps serving.
    e.rollouts.outcome = "FAILED"
    d2 = await e.deploy(build_id=await e.build(marker="two"))
    assert d2["status"] == "failed"
    assert "ECS kept the previous one" in d2["error"]
    assert "circuit breaker" in d2["error"]
    assert (await e.status())["live_release"]["version"] == 1

    e.rollouts.outcome = "COMPLETED"
    d3 = await e.deploy(build_id=await e.build(marker="three"))
    assert d3["status"] == "succeeded", d3
    releases = (await e.api.get(f"{ENV_URL}/releases", e.owner)).json()["items"]
    rb = await e.deploy(release_id=releases[-1]["id"])  # back to release 1: image already in ECR
    assert (rb["status"], rb["kind"]) == ("succeeded", "rollback")
    assert (await e.status())["live_release"]["version"] == 1
    tags = sorted(
        t
        for i in (await asyncio.to_thread(ecr.describe_images, repositoryName=repo))["imageDetails"]
        for t in i.get("imageTags", [])
    )
    assert tags == ["r1", "r2", "r3"]


async def test_root_images_are_refused_and_guards_hold(e: E) -> None:
    await run_on_aws(e)
    root = await e.deploy(build_id=await e.build(marker="root", user=""))
    assert root["status"] == "failed"
    assert "runs as root" in root["error"]

    # The environment and the network cannot disappear under a running service.
    assert (await e.api.delete(ENV_URL, e.owner)).status_code == 409
    stacks = (
        await e.api.get(f"/orgs/acme/infra/stacks?connection_id={e.connection_id}", e.owner)
    ).json()
    network = next(s for s in stacks if s["kind"] == "network")
    service = next(s for s in stacks if s["kind"] == "service")
    blocked = await e.api.post(
        f"/orgs/acme/infra/stacks/{network['id']}/destroy-plans", e.owner,
        json={"confirm": network["name"]},
    )  # fmt: skip
    assert blocked.status_code == 409
    no_lb = await e.api.post(
        "/orgs/acme/infra/network-plans", e.owner,
        json={"connection_id": e.connection_id, "region": REGION, "load_balancer": False},
    )  # fmt: skip
    assert no_lb.status_code == 409

    await e.run_plan(
        f"/orgs/acme/infra/stacks/{service['id']}/destroy-plans", {"confirm": service["name"]}
    )
    s = await e.status()
    assert s["target"] == "local"
    assert (await e.api.delete(ENV_URL, e.owner)).status_code == 204


async def test_needs_a_load_balancer_and_a_current_role(e: E) -> None:
    await e.db.execute("UPDATE cloud_connections SET template_version = '4b-1'")
    old = await e.api.post(
        "/orgs/acme/infra/service-plans", e.owner,
        json={"connection_id": e.connection_id, "region": REGION, "project": "web", "environment": "production"},
    )  # fmt: skip
    assert old.status_code == 409
    assert "predates apps on AWS" in old.json()["detail"]
    await e.db.execute("UPDATE cloud_connections SET template_version = '4c-1'")
    elsewhere = await e.api.post(
        "/orgs/acme/infra/service-plans", e.owner,
        json={"connection_id": e.connection_id, "region": "us-east-1", "project": "web", "environment": "production"},
    )  # fmt: skip
    assert elsewhere.status_code == 409
    assert "load balancer" in elsewhere.json()["detail"]
