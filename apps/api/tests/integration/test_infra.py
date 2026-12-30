"""Phase 4b end to end: real OpenTofu and the real AWS provider against moto (an open-source AWS
emulator) for STS, S3, and EC2; real Postgres, Redis, and Temporal.

Needs NIMBORA_TEST_TOFU (the tofu binary) and NIMBORA_TEST_TOFU_MIRROR (a provider mirror made
with `tofu providers mirror` from the module directory). CI provides both.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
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
from tests.helpers.caddy_process import free_port
from tests.integration.conftest import Api, Databases

TOFU = os.environ.get("NIMBORA_TEST_TOFU")
MIRROR = os.environ.get("NIMBORA_TEST_TOFU_MIRROR")
PLUGIN_CACHE = os.environ.get("NIMBORA_TEST_TOFU_PLUGIN_CACHE")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not (TOFU and MIRROR), reason="needs NIMBORA_TEST_TOFU and _MIRROR"),
]

ACCOUNT = "123456789012"  # moto's default account
ROLE = f"arn:aws:iam::{ACCOUNT}:role/NimboraAccess-test"
REGION = "eu-west-1"
NETWORK_RESOURCES = 12  # VPC, IGW, 2+2 subnets, 2 route tables, 4 associations
FINAL = ("no_changes", "awaiting_approval", "applied", "failed", "rejected", "discarded", "expired")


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
class Infra:
    api: Api
    owner: str
    connection_id: str
    moto: str
    owner_db: asyncpg.Connection

    async def plan_network(self, token: str | None = None, **body: Any) -> dict[str, Any]:
        r = await self.api.post(
            "/orgs/acme/infra/network-plans", token or self.owner,
            json={"connection_id": self.connection_id, "region": REGION, **body},
        )  # fmt: skip
        assert r.status_code == 202, r.text
        data: dict[str, Any] = r.json()
        return data

    async def plan(self, plan_id: str) -> dict[str, Any]:
        data: dict[str, Any] = (
            await self.api.get(f"/orgs/acme/infra/plans/{plan_id}", self.owner)
        ).json()
        return data

    async def settle(self, plan_id: str, *, until: tuple[str, ...] = FINAL) -> dict[str, Any]:
        for _ in range(1800):
            got = await self.plan(plan_id)
            if got["status"] in until:
                return got
            await asyncio.sleep(0.1)
        raise AssertionError(f"plan stuck in {got['status']}")

    async def log(self, plan_id: str) -> str:
        text: str = (
            await self.api.get(f"/orgs/acme/infra/plans/{plan_id}/log", self.owner)
        ).json()["content"]
        return text


@pytest.fixture
async def i(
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
) -> AsyncIterator[Infra]:
    for key, value in {
        "AWS_ACCESS_KEY_ID": "testing", "AWS_SECRET_ACCESS_KEY": "testing",
        "AWS_SHARED_CREDENTIALS_FILE": os.devnull, "AWS_CONFIG_FILE": os.devnull,
        "AWS_EC2_METADATA_DISABLED": "true",
    }.items():  # fmt: skip
        monkeypatch.setenv(key, value)
    async with httpx.AsyncClient() as http:  # start every test from an empty AWS
        (await http.post(f"{moto_url}/moto-api/reset")).raise_for_status()
    settings = make_settings(
        database_url=databases.app_url,
        redis_url=redis_url,
        temporal_address=temporal_env.client.service_client.config.target_host,
        temporal_task_queue=f"test-{uuid.uuid4().hex[:8]}",
        artifacts_dir=tmp_path / "artifacts",
        aws_principal_arn="arn:aws:iam::111111111111:role/nimbora-worker",
        aws_endpoint_url=moto_url,
        tofu_path=TOFU,
        tofu_mirror_dir=Path(MIRROR or "/nonexistent"),
        tofu_plugin_cache_dir=Path(PLUGIN_CACHE) if PLUGIN_CACHE else tmp_path_factory.getbasetemp() / "tofu-cache",
        infra_work_dir=tmp_path / "infra-work",
    )  # fmt: skip
    runtime = Runtime.create(settings)
    try:
        async with (
            build_worker(temporal_env.client, runtime),
            client_for(create_app(settings)) as client,
        ):
            api = Api(client)
            owner = await api.signup("owner@example.com")
            await api.create_org(owner, "acme")
            r = await api.post(
                "/orgs/acme/cloud/connections",
                owner,
                json={"name": "prod", "default_region": REGION},
            )
            cid = r.json()["id"]
            await api.patch(f"/orgs/acme/cloud/connections/{cid}", owner, json={"role_arn": ROLE})
            # Verification itself is covered with the simulated STS (test_cloud_connections); moto
            # does not evaluate trust policies, so mark the connection verified directly.
            await owner_db.execute(
                "UPDATE cloud_connections SET status = 'verified', template_version = '4b-1', "
                "verified_at = now() WHERE id = $1",
                uuid.UUID(cid),
            )
            await asyncio.to_thread(
                aws(moto_url, "s3").create_bucket,
                Bucket=state_bucket_name(ACCOUNT, uuid.UUID(cid)),
                CreateBucketConfiguration={"LocationConstraint": REGION},
            )
            yield Infra(api, owner, cid, moto_url, owner_db)
    finally:
        await runtime.close()


def vpcs(moto_url: str) -> list[dict[str, Any]]:
    out = aws(moto_url, "ec2").describe_vpcs(
        Filters=[{"Name": "tag:managed-by", "Values": ["nimbora"]}]
    )
    return list(out["Vpcs"])


async def test_plan_approve_apply_and_destroy(i: Infra) -> None:
    admin = await i.api.add_member(i.owner, "acme", "admin@example.com", "admin")
    plan = await i.plan_network(cidr_block="10.50.0.0/16")
    assert plan["status"] == "planning"
    planned = await i.settle(plan["id"])
    assert planned["status"] == "awaiting_approval", await i.log(plan["id"])
    summary = planned["summary"]
    assert (summary["add"], summary["change"], summary["destroy"]) == (NETWORK_RESOURCES, 0, 0)
    assert {"aws_vpc.main", "aws_internet_gateway.main"} <= {
        r["address"] for r in summary["resources"]
    }
    assert planned["can_self_approve"] is False  # another admin exists
    assert await asyncio.to_thread(vpcs, i.moto) == []  # planning changes nothing

    # Two people: the requester cannot approve while another admin can.
    own = await i.api.post(
        f"/orgs/acme/infra/plans/{plan['id']}/approve",
        i.owner,
        json={"confirm": "network-eu-west-1"},
    )
    assert own.status_code == 403
    # One open plan per stack.
    again = await i.api.post(
        "/orgs/acme/infra/network-plans",
        i.owner,
        json={"connection_id": i.connection_id, "region": REGION},
    )
    assert again.status_code == 409

    approved = await i.api.post(f"/orgs/acme/infra/plans/{plan['id']}/approve", admin)
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "applying"
    applied = await i.settle(plan["id"], until=("applied", "failed"))
    log = await i.log(plan["id"])
    assert applied["status"] == "applied", log
    assert "Apply complete! Resources: 12 added" in log

    [vpc] = await asyncio.to_thread(vpcs, i.moto)
    assert vpc["CidrBlock"] == "10.50.0.0/16"
    stacks = (
        await i.api.get(f"/orgs/acme/infra/stacks?connection_id={i.connection_id}", i.owner)
    ).json()
    [stack] = stacks
    assert (stack["name"], stack["status"], stack["spec"]) == (
        "network-eu-west-1",
        "ready",
        {"cidr_block": "10.50.0.0/16", "load_balancer": False},
    )
    assert stack["outputs"]["vpc_id"] == vpc["VpcId"]
    assert len(stack["outputs"]["public_subnet_ids"]) == 2
    assert len(stack["outputs"]["private_subnet_ids"]) == 2

    # Same inputs again: nothing to do, nothing to approve.
    same = await i.settle((await i.plan_network(cidr_block="10.50.0.0/16"))["id"])
    assert same["status"] == "no_changes"

    # Infrastructure blocks removing the connection.
    blocked = await i.api.delete(f"/orgs/acme/cloud/connections/{i.connection_id}", i.owner)
    assert blocked.status_code == 409

    destroy_url = f"/orgs/acme/infra/stacks/{stack['id']}/destroy-plans"
    assert (await i.api.post(destroy_url, i.owner, json={"confirm": "network"})).status_code == 422
    destroy = (await i.api.post(destroy_url, i.owner, json={"confirm": "network-eu-west-1"})).json()
    planned_destroy = await i.settle(destroy["id"])
    assert planned_destroy["summary"]["destroy"] == NETWORK_RESOURCES
    await i.api.post(f"/orgs/acme/infra/plans/{destroy['id']}/approve", admin)
    done = await i.settle(destroy["id"], until=("applied", "failed"))
    assert done["status"] == "applied", await i.log(destroy["id"])
    assert await asyncio.to_thread(vpcs, i.moto) == []
    gone = (await i.api.get(f"/orgs/acme/infra/stacks/{stack['id']}", i.owner)).json()
    assert (gone["status"], gone["outputs"]) == ("destroyed", {})
    assert (
        await i.api.delete(f"/orgs/acme/cloud/connections/{i.connection_id}", i.owner)
    ).status_code == 204

    rows = await i.owner_db.fetch("SELECT action, actor_type FROM audit_events ORDER BY id")
    actions = [r["action"] for r in rows]
    for expected in (
        "infra.apply_planned",
        "infra.approve",
        "infra.apply_applied",
        "infra.destroy_planned",
        "infra.destroy_applied",
    ):
        assert expected in actions


async def test_single_admin_can_self_approve_with_confirmation(i: Infra) -> None:
    plan = await i.settle((await i.plan_network())["id"])
    assert plan["can_self_approve"] is True
    url = f"/orgs/acme/infra/plans/{plan['id']}/approve"
    unconfirmed = await i.api.post(url, i.owner)
    assert unconfirmed.status_code == 422
    ok = await i.api.post(url, i.owner, json={"confirm": "network-eu-west-1"})
    assert ok.status_code == 200, ok.text
    assert ok.json()["self_approved"] is True
    assert (await i.settle(plan["id"], until=("applied", "failed")))["status"] == "applied"
    meta = await i.owner_db.fetchval(
        "SELECT metadata FROM audit_events WHERE action = 'infra.approve'"
    )
    assert '"self_approved": true' in meta


async def test_permissions_reject_discard_and_tokens(i: Infra) -> None:
    dev = await i.api.add_member(i.owner, "acme", "dev@example.com", "developer")
    admin = await i.api.add_member(i.owner, "acme", "admin@example.com", "admin")
    denied = await i.api.post(
        "/orgs/acme/infra/network-plans",
        dev,
        json={"connection_id": i.connection_id, "region": REGION},
    )
    assert denied.status_code == 403
    assert (await i.api.get("/orgs/acme/infra/stacks", dev)).status_code == 200  # read is fine

    first = await i.settle((await i.plan_network())["id"])
    assert (
        await i.api.post(f"/orgs/acme/infra/plans/{first['id']}/approve", dev)
    ).status_code == 403
    assert (
        await i.api.post(f"/orgs/acme/infra/plans/{first['id']}/discard", admin)
    ).status_code == 403
    rejected = await i.api.post(f"/orgs/acme/infra/plans/{first['id']}/reject", admin)
    assert rejected.json()["status"] == "rejected"

    second = await i.settle((await i.plan_network(cidr_block="10.60.0.0/16"))["id"])
    discarded = await i.api.post(f"/orgs/acme/infra/plans/{second['id']}/discard", i.owner)
    assert discarded.json()["status"] == "discarded"

    refused = await i.api.post(
        "/orgs/acme/tokens", i.owner, json={"name": "ci", "scopes": ["infra:approve"]}
    )
    assert refused.status_code == 403
    token = (
        await i.api.post(
            "/orgs/acme/tokens",
            i.owner,
            json={"name": "ci", "scopes": ["infra:write", "infra:read"]},
        )
    ).json()["token"]
    third = await i.settle((await i.plan_network(token=token))["id"])
    assert third["status"] == "awaiting_approval"
    assert (await i.api.get(f"/orgs/acme/infra/stacks/{third['stack_id']}/plans", i.owner)).json()[
        "items"
    ][0]["id"] == third["id"]
    assert await asyncio.to_thread(vpcs, i.moto) == []


async def test_expired_and_tampered_plans_are_not_applied(i: Infra, tmp_path: Path) -> None:
    admin = await i.api.add_member(i.owner, "acme", "admin@example.com", "admin")
    plan = await i.settle((await i.plan_network())["id"])
    await i.owner_db.execute(
        "UPDATE infra_plans SET expires_at = now() - interval '1 minute' WHERE id = $1",
        uuid.UUID(plan["id"]),
    )
    late = await i.api.post(f"/orgs/acme/infra/plans/{plan['id']}/approve", admin)
    assert late.status_code == 409
    assert (await i.plan(plan["id"]))["status"] == "expired"

    fresh = await i.settle((await i.plan_network())["id"])
    org_id = await i.owner_db.fetchval(
        "SELECT org_id FROM infra_plans WHERE id = $1", uuid.UUID(fresh["id"])
    )
    saved = tmp_path / "artifacts" / "infra" / str(org_id) / f"{fresh['id']}.tfplan"
    saved.write_bytes(saved.read_bytes() + b"tampered")
    await i.api.post(f"/orgs/acme/infra/plans/{fresh['id']}/approve", admin)
    failed = await i.settle(fresh["id"], until=("applied", "failed"))
    assert failed["status"] == "failed"
    assert "missing or was modified" in failed["error"]
    stack = (await i.api.get(f"/orgs/acme/infra/stacks/{fresh['stack_id']}", i.owner)).json()
    assert stack["status"] == "empty"  # nothing ran, so the stack is not marked failed
    assert await asyncio.to_thread(vpcs, i.moto) == []


async def test_session_secrets_never_reach_the_log(i: Infra) -> None:
    plan = await i.settle((await i.plan_network())["id"])
    log = await i.log(plan["id"])
    assert "$ tofu init" in log
    assert "$ tofu plan" in log
    # moto issues session credentials starting with these prefixes; none may appear in output.
    for marker in ("ASIA", "FQoGZXIvYXdz", "testing"):
        assert marker not in log


async def test_connection_must_support_infra(i: Infra) -> None:
    await i.owner_db.execute("UPDATE cloud_connections SET template_version = '4a-1'")
    r = await i.api.post(
        "/orgs/acme/infra/network-plans",
        i.owner,
        json={"connection_id": i.connection_id, "region": REGION},
    )
    assert r.status_code == 409
    assert "Update the CloudFormation stack" in r.json()["detail"]
    conn = (await i.api.get(f"/orgs/acme/cloud/connections/{i.connection_id}", i.owner)).json()
    assert conn["infra_ready"] is False


@pytest.mark.parametrize(
    "cidr", ["8.8.0.0/16", "10.0.0.0/24", "10.0.0.0/8", "10.40.0.1/16", "fd00::/48"]
)
async def test_cidr_validation(i: Infra, cidr: str) -> None:
    r = await i.api.post(
        "/orgs/acme/infra/network-plans", i.owner,
        json={"connection_id": i.connection_id, "region": REGION, "cidr_block": cidr},
    )  # fmt: skip
    assert r.status_code == 422, r.text
