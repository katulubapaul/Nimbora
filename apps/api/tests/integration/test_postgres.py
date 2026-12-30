"""Phase 4d: PostgreSQL on RDS for environments on ECS (real OpenTofu against moto)."""

from __future__ import annotations

import asyncio
from typing import Any

from tests.integration.test_ecs_deployments import (
    ENV_URL,
    REGION,
    E,
    aws,
    pytestmark,
    run_on_aws,
)

__all__ = ["pytestmark"]
# The `e` and `moto_url` fixtures come from tests/integration/conftest_ecs.py (via conftest).

PG = {"project": "web", "environment": "production"}


async def plan_pg(e: E, **extra: Any) -> dict[str, Any]:
    return await e.run_plan("/orgs/acme/infra/postgres-plans", {**PG, **extra})


async def stacks(e: E) -> dict[str, dict[str, Any]]:
    rows = (
        await e.api.get(f"/orgs/acme/infra/stacks?connection_id={e.connection_id}", e.owner)
    ).json()
    return {s["kind"]: s for s in rows}


async def test_database_for_an_app_on_aws(e: E) -> None:
    early = await e.api.post("/orgs/acme/infra/postgres-plans", e.owner, json=PG)
    assert early.status_code == 409  # the environment does not run on AWS yet
    await run_on_aws(e)
    variables = f"{ENV_URL}/variables"
    # Without a Nimbora database, PG* variables are the app's own business.
    r = await e.api.request("PUT", f"{variables}/PGUSER", e.owner, json={"value": "me"})
    assert r.status_code == 200, r.text

    plan = await plan_pg(e)
    assert plan["stack_name"] == "postgres-web-production"
    addresses = {r["address"] for r in plan["summary"]["resources"]}
    assert {"aws_db_instance.db", "aws_db_subnet_group.db", "aws_security_group.db"} <= addresses

    s = await stacks(e)
    pg = s["postgres"]
    assert pg["status"] == "ready"
    assert pg["outputs"]["secret_arn"].startswith(f"arn:aws:secretsmanager:{REGION}:")
    assert "password" not in str(pg["outputs"]).lower().replace("secret_arn", "")

    rds = aws(e.moto, "rds")
    [inst] = (await asyncio.to_thread(rds.describe_db_instances))["DBInstances"]
    assert inst["Engine"] == "postgres"
    assert inst["DBInstanceClass"] == "db.t4g.micro"
    assert inst["StorageEncrypted"] is True
    assert inst["PubliclyAccessible"] is False
    assert inst["BackupRetentionPeriod"] == 7
    assert inst["DBSubnetGroup"]["Subnets"]
    private = set(s["network"]["outputs"]["private_subnet_ids"])
    assert {x["SubnetIdentifier"] for x in inst["DBSubnetGroup"]["Subnets"]} == private

    ec2 = aws(e.moto, "ec2")
    [sg] = (
        await asyncio.to_thread(
            ec2.describe_security_groups,
            GroupIds=[inst["VpcSecurityGroups"][0]["VpcSecurityGroupId"]],
        )
    )["SecurityGroups"]
    [rule] = sg["IpPermissions"]
    assert (rule["FromPort"], rule["ToPort"]) == (5432, 5432)
    assert [p["GroupId"] for p in rule["UserIdGroupPairs"]] == [
        s["service"]["outputs"]["task_security_group_id"]
    ]
    assert rule.get("IpRanges", []) == []  # no CIDR access at all

    # Now Nimbora sets PG*: new ones are refused, and an old one blocks deployments.
    r = await e.api.request("PUT", f"{variables}/PGHOST", e.owner, json={"value": "x"})
    assert r.status_code == 409
    assert "database" in r.json()["detail"]
    clash = await e.deploy(build_id=await e.build(marker="clash"))
    assert clash["status"] == "failed"
    assert "PGUSER would override" in clash["error"]
    assert (await e.api.delete(f"{variables}/PGUSER", e.owner)).status_code == 204

    # Deployments now hand the app its database; the password only as an ECS secret reference.
    d = await e.deploy(build_id=await e.build(marker="db"))
    assert d["status"] == "succeeded", d
    ecs = aws(e.moto, "ecs")
    svc = (
        await asyncio.to_thread(
            ecs.describe_services,
            cluster=s["service"]["spec"]["cluster_arn"],
            services=[s["service"]["outputs"]["service_name"]],
        )
    )["services"][0]
    td = (
        await asyncio.to_thread(ecs.describe_task_definition, taskDefinition=svc["taskDefinition"])
    )["taskDefinition"]
    [c] = td["containerDefinitions"]
    env = {x["name"]: x["value"] for x in c["environment"]}
    assert env["PGHOST"] == pg["outputs"]["host"]
    assert (env["PGDATABASE"], env["PGUSER"], env["PGSSLMODE"]) == ("app", "app", "require")
    assert c["secrets"] == [
        {"name": "PGPASSWORD", "valueFrom": f"{pg['outputs']['secret_arn']}:password::"}
    ]
    assert "PGPASSWORD" not in env

    # Order of teardown: database, then app, then network.
    svc_destroy = await e.api.post(
        f"/orgs/acme/infra/stacks/{s['service']['id']}/destroy-plans",
        e.owner,
        json={"confirm": s["service"]["name"]},
    )
    assert svc_destroy.status_code == 409
    assert (await e.api.delete(ENV_URL, e.owner)).status_code == 409
    await e.run_plan(f"/orgs/acme/infra/stacks/{pg['id']}/destroy-plans", {"confirm": pg["name"]})
    assert (await asyncio.to_thread(rds.describe_db_instances))["DBInstances"] == []
    snapshots = (await asyncio.to_thread(rds.describe_db_snapshots))["DBSnapshots"]
    assert [x["DBSnapshotIdentifier"].startswith("nimbora-") for x in snapshots] == [
        True
    ]  # final snapshot kept

    d2 = await e.deploy(build_id=await e.build(marker="no-db"))
    assert d2["status"] == "succeeded", d2
    svc = (
        await asyncio.to_thread(
            ecs.describe_services,
            cluster=s["service"]["spec"]["cluster_arn"],
            services=[s["service"]["outputs"]["service_name"]],
        )
    )["services"][0]
    td = (
        await asyncio.to_thread(ecs.describe_task_definition, taskDefinition=svc["taskDefinition"])
    )["taskDefinition"]
    assert not td["containerDefinitions"][0].get("secrets")


async def test_rules(e: E) -> None:
    await run_on_aws(e)
    await e.db.execute("UPDATE cloud_connections SET template_version = '4c-1'")
    old = await e.api.post("/orgs/acme/infra/postgres-plans", e.owner, json=PG)
    assert old.status_code == 409
    assert "predates databases" in old.json()["detail"]
    await e.db.execute("UPDATE cloud_connections SET template_version = '4d-1'")
    for bad in ({"instance_class": "db.r6g.16xlarge"}, {"storage_gb": 5}, {"engine_version": "9"}):
        r = await e.api.post("/orgs/acme/infra/postgres-plans", e.owner, json={**PG, **bad})
        assert r.status_code == 422, bad
    await plan_pg(e, storage_gb=40)
    shrink = await e.api.post(
        "/orgs/acme/infra/postgres-plans", e.owner, json={**PG, "storage_gb": 30}
    )
    assert shrink.status_code == 409
    down = await e.api.post(
        "/orgs/acme/infra/postgres-plans",
        e.owner,
        json={**PG, "storage_gb": 40, "engine_version": "16"},
    )
    assert down.status_code == 409
    dev = await e.api.add_member(e.owner, "acme", "dev@example.com", "developer")
    assert (await e.api.post("/orgs/acme/infra/postgres-plans", dev, json=PG)).status_code == 403
