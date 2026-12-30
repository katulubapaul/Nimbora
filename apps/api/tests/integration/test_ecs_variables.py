"""Phase 5a on ECS: plain variables in the task definition, secrets in the customer's Secrets
Manager (moto), referenced by exact version. Real OpenTofu; not verified against real AWS."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from tests.integration.test_ecs_deployments import ENV_URL, E, aws, pytestmark, run_on_aws

__all__ = ["pytestmark"]

VARS = f"{ENV_URL}/variables"
SECRET = "s3cret-on-ecs"


async def put(e: E, name: str, value: str, *, secret: bool = False) -> None:
    r = await e.api.request(
        "PUT", f"{VARS}/{name}", e.owner, json={"value": value, "secret": secret}
    )
    assert r.status_code == 200, r.text


async def live_container(e: E) -> dict[str, Any]:
    stack = await e.db.fetchrow(
        "SELECT spec, outputs FROM infra_stacks WHERE kind = 'service' AND status = 'ready'"
    )
    assert stack is not None
    spec, outputs = (json.loads(v) if isinstance(v, str) else v for v in stack)
    ecs = aws(e.moto, "ecs")
    [svc] = (
        await asyncio.to_thread(
            ecs.describe_services, cluster=spec["cluster_arn"], services=[outputs["service_name"]]
        )
    )["services"]
    td = (
        await asyncio.to_thread(ecs.describe_task_definition, taskDefinition=svc["taskDefinition"])
    )["taskDefinition"]
    assert SECRET not in json.dumps(td, default=str)  # values never enter task definitions
    container: dict[str, Any] = td["containerDefinitions"][0]
    return container


async def test_variables_and_secrets_on_ecs(e: E) -> None:
    await run_on_aws(e)
    env_id = await e.db.fetchval("SELECT id FROM environments WHERE name = 'production'")
    name = f"nimbora/{env_id}/app"
    sm = aws(e.moto, "secretsmanager")

    # Plain variables work with any ECS-capable role.
    await put(e, "GREETING", "hello")
    d = await e.deploy(build_id=await e.build(marker="plain"))
    assert d["status"] == "succeeded", d
    c = await live_container(e)
    assert {x["name"]: x["value"] for x in c["environment"]} == {
        "GREETING": "hello",
        "PORT": "8080",
    }
    assert not c.get("secrets")

    # Secrets need a 5a-1 role: refused clearly, before anything is written.
    await put(e, "API_KEY", SECRET, secret=True)
    d = await e.deploy(build_id=await e.build(marker="old-role"))
    assert d["status"] == "failed"
    assert "predates secrets on ECS" in d["error"]
    assert (await asyncio.to_thread(sm.list_secrets))["SecretList"] == []

    await e.db.execute("UPDATE cloud_connections SET template_version = '5a-1'")
    d1 = await e.deploy(build_id=await e.build(marker="secret-1"))
    assert d1["status"] == "succeeded", d1
    c = await live_container(e)
    [ref] = c["secrets"]
    assert ref["name"] == "API_KEY"
    arn, key, stage, version = ref["valueFrom"].rsplit(":", 3)
    assert (key, stage) == ("API_KEY", "")
    info = await asyncio.to_thread(sm.describe_secret, SecretId=name)
    assert info["ARN"] == arn
    assert info["KmsKeyId"].startswith("alias/nimbora-secrets-")
    assert {"Key": "managed-by", "Value": "nimbora"} in info["Tags"]
    got = await asyncio.to_thread(sm.get_secret_value, SecretId=arn, VersionId=version)
    assert json.loads(got["SecretString"]) == {"API_KEY": SECRET}

    # A new value is a new version; the old deployment keeps pointing at the old one.
    await put(e, "API_KEY", SECRET + "-2", secret=True)
    d2 = await e.deploy(build_id=await e.build(marker="secret-2"))
    assert d2["status"] == "succeeded", d2
    [ref2] = (await live_container(e))["secrets"]
    version2 = ref2["valueFrom"].rsplit(":", 1)[1]
    assert version2 != version
    old = await asyncio.to_thread(sm.get_secret_value, SecretId=arn, VersionId=version)
    assert json.loads(old["SecretString"]) == {"API_KEY": SECRET}

    # Destroying the app schedules the secret for deletion (7-day recovery window) ...
    stack = (
        await e.api.get(f"/orgs/acme/infra/stacks?connection_id={e.connection_id}", e.owner)
    ).json()
    [svc] = [s for s in stack if s["kind"] == "service"]
    done = await e.run_plan(
        f"/orgs/acme/infra/stacks/{svc['id']}/destroy-plans", {"confirm": svc["name"]}
    )
    log = (await e.api.get(f"/orgs/acme/infra/plans/{done['id']}/log", e.owner)).json()
    assert f"Scheduled the app's secrets ({name}) for deletion in 7 days" in log["content"]
    assert "DeletedDate" in await asyncio.to_thread(sm.describe_secret, SecretId=name)

    # ... and running the app on AWS again restores it on the next deployment.
    await run_on_aws(e)
    d3 = await e.deploy(build_id=await e.build(marker="restored"))
    assert d3["status"] == "succeeded", d3
    assert "DeletedDate" not in await asyncio.to_thread(sm.describe_secret, SecretId=name)
    [ref3] = (await live_container(e))["secrets"]
    now = await asyncio.to_thread(
        sm.get_secret_value, SecretId=arn, VersionId=ref3["valueFrom"].rsplit(":", 1)[1]
    )
    assert json.loads(now["SecretString"]) == {"API_KEY": SECRET + "-2"}
