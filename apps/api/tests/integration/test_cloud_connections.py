"""Phase 4a: AWS connections end to end (real Postgres, Redis, Temporal; simulated STS)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import asyncpg
import pytest
from temporalio.testing import WorkflowEnvironment

from nimbora.core.runtime import Runtime
from nimbora.main import create_app
from nimbora.modules.providers.aws import templates
from nimbora.worker import build_worker
from tests.conftest import SettingsFactory, client_for
from tests.helpers import fake_aws as fa
from tests.integration.conftest import Api, Databases

pytestmark = pytest.mark.integration

ROLE = f"arn:aws:iam::{fa.CUSTOMER_ACCOUNT}:role/NimboraAccess-test"
BASE = "/orgs/acme/cloud/connections"


@dataclass
class C:
    api: Api
    sts: fa.FakeSTS
    owner: str

    async def create(self, name: str = "prod", token: str | None = None) -> dict[str, Any]:
        r = await self.api.post(
            BASE, token or self.owner, json={"name": name, "default_region": "eu-west-1"}
        )
        assert r.status_code == 201, r.text
        data: dict[str, Any] = r.json()
        return data

    async def set_role(self, cid: str, arn: str = ROLE) -> dict[str, Any]:
        r = await self.api.patch(f"{BASE}/{cid}", self.owner, json={"role_arn": arn})
        assert r.status_code == 200, r.text
        data: dict[str, Any] = r.json()
        return data

    async def verify(self, cid: str) -> dict[str, Any]:
        r = await self.api.post(f"{BASE}/{cid}/verify", self.owner)
        assert r.status_code == 202, r.text
        assert r.json()["status"] == "verifying"
        for _ in range(300):
            got: dict[str, Any] = (await self.api.get(f"{BASE}/{cid}", self.owner)).json()
            if got["status"] != "verifying":
                return got
            await asyncio.sleep(0.1)
        raise AssertionError("verification did not finish")

    def customer_creates_role(self, setup: dict[str, Any], arn: str = ROLE) -> None:
        """What CloudFormation would do: the role gets the template's trust policy verbatim."""
        role = setup["template"]["Resources"]["NimboraAccessRole"]["Properties"]
        self.sts.roles[arn] = role["AssumeRolePolicyDocument"]


@pytest.fixture
async def c(
    make_settings: SettingsFactory,
    databases: Databases,
    redis_url: str,
    clean_state: None,
    temporal_env: WorkflowEnvironment,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[C]:
    for key, value in fa.nimbora_credentials_env().items():
        monkeypatch.setenv(key, value)
    fake = fa.FakeSTS()
    async with fa.FakeSTSServer(fake) as sts:
        settings = make_settings(
            database_url=databases.app_url,
            redis_url=redis_url,
            temporal_address=temporal_env.client.service_client.config.target_host,
            temporal_task_queue=f"test-{uuid.uuid4().hex[:8]}",
            aws_principal_arn=fa.NIMBORA_ARN,
            aws_endpoint_url=sts.url,
        )
        runtime = Runtime.create(settings)
        try:
            async with (
                build_worker(temporal_env.client, runtime),
                client_for(create_app(settings)) as client,
            ):
                api = Api(client)
                owner = await api.signup("owner@example.com")
                await api.create_org(owner, "acme")
                yield C(api, sts, owner)
        finally:
            await runtime.close()


async def test_connect_and_verify(c: C, owner_db: asyncpg.Connection) -> None:
    status = (await c.api.get("/orgs/acme/cloud/status", c.owner)).json()
    assert status == {"aws_enabled": True, "reason": None, "principal_arn": fa.NIMBORA_ARN}
    conn = await c.create()
    assert conn["status"] == "pending"
    assert conn["external_id"].startswith("nimbora-")
    assert len(conn["external_id"]) == 40
    assert (conn["role_arn"], conn["default_region"]) == (None, "eu-west-1")

    setup = (await c.api.get(f"{BASE}/{conn['id']}/setup", c.owner)).json()
    stmt = setup["trust_policy"]["Statement"][0]
    assert stmt["Principal"] == {"AWS": fa.NIMBORA_ARN}
    assert stmt["Condition"] == {"StringEquals": {"sts:ExternalId": conn["external_id"]}}
    role = setup["template"]["Resources"]["NimboraAccessRole"]["Properties"]
    assert role["AssumeRolePolicyDocument"] == setup["trust_policy"]
    # State bucket, tagged networks, and nimbora-* app resources only; nothing account-wide.
    names = [p["PolicyName"] for p in role["Policies"]]
    assert names[:2] == ["nimbora-state", "nimbora-network"]
    assert all(n.startswith("nimbora-") for n in names)
    assert "ManagedPolicyArns" not in role
    assert setup["template_version"] == templates.TEMPLATE_VERSION
    assert setup["state_bucket"] is None  # known once the role ARN gives the account
    assert setup["role_name"] == role["RoleName"]
    assert "--region eu-west-1" in setup["commands"][0]

    c.customer_creates_role(setup)
    updated = await c.set_role(conn["id"])
    assert (updated["status"], updated["account_id"]) == ("pending", fa.CUSTOMER_ACCOUNT)
    done = await c.verify(conn["id"])
    assert done["status"] == "verified", done
    assert done["last_error"] is None
    assert done["verified_at"] is not None
    # The simulated STS has no S3, so the state bucket check fails: a verified 4a-era role.
    assert (done["template_version"], done["infra_ready"]) == ("4a-1", False)
    # Assumed with the external ID, checked the session, probed without the external ID.
    # ListRoleTags: the 4e+ template tag lookup (the simulated STS answers it as unsupported).
    assert c.sts.calls == [
        "AssumeRole external_id",
        "GetCallerIdentity",
        "ListRoleTags",
        "AssumeRole",
    ]

    rows = await owner_db.fetch("SELECT action, outcome, actor_type FROM audit_events ORDER BY id")
    got = [(r["action"], r["outcome"], r["actor_type"]) for r in rows]
    assert ("cloud_connection.create", "success", "user") in got
    assert ("cloud_connection.verify", "success", "user") in got
    assert ("cloud_connection.verify_result", "success", "system") in got

    # A different role must be verified again.
    other = f"arn:aws:iam::{fa.CUSTOMER_ACCOUNT}:role/path/to/Other"
    reset = await c.set_role(conn["id"], other)
    assert (reset["status"], reset["verified_at"]) == ("pending", None)


async def test_role_without_external_id_condition_is_refused(c: C) -> None:
    conn = await c.create()
    c.sts.roles[ROLE] = {
        "Version": "2012-10-17",
        "Statement": [
            {"Effect": "Allow", "Principal": {"AWS": fa.NIMBORA_ARN}, "Action": "sts:AssumeRole"}
        ],
    }
    await c.set_role(conn["id"])
    done = await c.verify(conn["id"])
    assert done["status"] == "failed"
    assert "without the external ID" in done["last_error"]


@pytest.mark.parametrize("problem", ["missing", "wrong_external_id", "other_principal"])
async def test_roles_nimbora_cannot_assume(c: C, problem: str) -> None:
    conn = await c.create()
    setup = (await c.api.get(f"{BASE}/{conn['id']}/setup", c.owner)).json()
    if problem != "missing":
        policy = setup["trust_policy"]
        stmt = policy["Statement"][0]
        if problem == "wrong_external_id":
            stmt["Condition"]["StringEquals"]["sts:ExternalId"] = "nimbora-someone-else"
        else:
            stmt["Principal"]["AWS"] = "arn:aws:iam::333333333333:role/not-nimbora"
        c.sts.roles[ROLE] = policy
    await c.set_role(conn["id"])
    done = await c.verify(conn["id"])
    assert done["status"] == "failed"
    assert "could not assume the role" in done["last_error"]


async def test_transient_errors_are_retried(c: C) -> None:
    conn = await c.create()
    c.customer_creates_role((await c.api.get(f"{BASE}/{conn['id']}/setup", c.owner)).json())
    await c.set_role(conn["id"])
    c.sts.throttle = True
    r = await c.api.post(f"{BASE}/{conn['id']}/verify", c.owner)
    assert r.status_code == 202
    assert (await c.api.post(f"{BASE}/{conn['id']}/verify", c.owner)).status_code == 409
    for _ in range(100):
        if c.sts.calls:
            break
        await asyncio.sleep(0.05)
    c.sts.throttle = False  # AWS recovers before the activity's next attempt
    for _ in range(300):
        got = (await c.api.get(f"{BASE}/{conn['id']}", c.owner)).json()
        if got["status"] != "verifying":
            break
        await asyncio.sleep(0.1)
    assert got["status"] == "verified", got


async def test_missing_worker_credentials(c: C, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AWS_ACCESS_KEY_ID")
    monkeypatch.delenv("AWS_SECRET_ACCESS_KEY")
    conn = await c.create()
    await c.set_role(conn["id"])
    done = await c.verify(conn["id"])
    assert done["status"] == "failed"
    assert "no AWS credentials" in done["last_error"]


async def test_permissions_and_isolation(c: C) -> None:
    conn = await c.create()
    dev = await c.api.add_member(c.owner, "acme", "dev@example.com", "developer")
    viewer = await c.api.add_member(c.owner, "acme", "viewer@example.com", "viewer")
    for member in (dev, viewer):
        assert (await c.api.get(BASE, member)).json()["items"][0]["id"] == conn["id"]
        assert (await c.api.get(f"{BASE}/{conn['id']}/setup", member)).status_code == 200
        assert (await c.api.post(BASE, member, json={"name": "x"})).status_code == 403
        assert (await c.api.post(f"{BASE}/{conn['id']}/verify", member)).status_code == 403
        assert (await c.api.delete(f"{BASE}/{conn['id']}", member)).status_code == 403

    refused = await c.api.post(
        "/orgs/acme/tokens", c.owner, json={"name": "ci", "scopes": ["cloud:write"]}
    )
    assert refused.status_code == 403
    token = (
        await c.api.post(
            "/orgs/acme/tokens", c.owner, json={"name": "ci", "scopes": ["cloud:read"]}
        )
    ).json()["token"]
    assert (await c.api.get(BASE, token)).status_code == 200

    stranger = await c.api.signup("stranger@example.com")
    await c.api.create_org(stranger, "other")
    assert (
        await c.api.get(f"/orgs/acme/cloud/connections/{conn['id']}", stranger)
    ).status_code == 404
    assert (
        await c.api.get(f"/orgs/other/cloud/connections/{conn['id']}", stranger)
    ).status_code == 404

    assert (await c.api.delete(f"{BASE}/{conn['id']}", c.owner)).status_code == 204
    assert (await c.api.get(BASE, c.owner)).json()["items"] == []


@pytest.mark.parametrize(
    "arn",
    [
        "arn:aws:iam::12345678901:role/x",  # 11 digits
        "arn:aws:iam::123456789012:user/alice",  # a user, not a role
        "arn:aws-cn:iam::123456789012:role/x",  # other partitions are not supported yet
        "arn:aws:iam::123456789012:role/bad name",
        "arn:aws:sts::123456789012:assumed-role/x/y",
    ],
)
async def test_role_arn_validation(c: C, arn: str) -> None:
    conn = await c.create()
    r = await c.api.patch(f"{BASE}/{conn['id']}", c.owner, json={"role_arn": arn})
    assert r.status_code == 422, r.text


async def test_input_rules(c: C) -> None:
    conn = await c.create()
    assert (await c.api.post(BASE, c.owner, json={"name": "prod"})).status_code == 409
    bad_region = await c.api.post(BASE, c.owner, json={"name": "x", "default_region": "mars-1"})
    assert bad_region.status_code == 422
    extra = await c.api.post(BASE, c.owner, json={"name": "x", "external_id": "mine"})
    assert extra.status_code == 422  # the external ID is never chosen by the user
    no_role = await c.api.post(f"{BASE}/{conn['id']}/verify", c.owner)
    assert no_role.status_code == 409


async def test_not_configured(api: Api) -> None:
    owner = await api.signup("owner@example.com")
    await api.create_org(owner, "acme")
    status = (await api.get("/orgs/acme/cloud/status", owner)).json()
    assert status["aws_enabled"] is False
    assert "NIMBORA_AWS_PRINCIPAL_ARN" in status["reason"]
    assert (await api.post(BASE, owner, json={"name": "prod"})).status_code == 503


async def _wait_settled(c: C, cid: str, rounds: int = 600) -> dict[str, Any]:
    for _ in range(rounds):
        got: dict[str, Any] = (await c.api.get(f"{BASE}/{cid}", c.owner)).json()
        if got["status"] != "verifying":
            return got
        await asyncio.sleep(0.1)
    raise AssertionError("verification did not settle")


async def test_aws_down_for_good_fails_with_a_generic_message(c: C) -> None:
    conn = await c.create()
    await c.set_role(conn["id"])
    c.sts.throttle = True  # every attempt fails transiently (about 35 s of backoff)
    assert (await c.api.post(f"{BASE}/{conn['id']}/verify", c.owner)).status_code == 202
    done = await _wait_settled(c, conn["id"], rounds=900)
    assert done["status"] == "failed"
    assert "could not reach AWS" in done["last_error"]


async def test_result_for_an_old_role_arn_is_discarded(c: C) -> None:
    conn = await c.create()
    c.customer_creates_role((await c.api.get(f"{BASE}/{conn['id']}/setup", c.owner)).json())
    await c.set_role(conn["id"])
    c.sts.throttle = True
    assert (await c.api.post(f"{BASE}/{conn['id']}/verify", c.owner)).status_code == 202
    for _ in range(100):
        if c.sts.calls:
            break
        await asyncio.sleep(0.05)
    other = f"arn:aws:iam::{fa.CUSTOMER_ACCOUNT}:role/Replacement"
    await c.set_role(conn["id"], other)  # changed while the first verification is retrying
    c.sts.throttle = False
    await asyncio.sleep(8)  # long enough for the retry to run and finish
    got = (await c.api.get(f"{BASE}/{conn['id']}", c.owner)).json()
    assert (got["status"], got["role_arn"], got["verified_at"]) == ("pending", other, None)
