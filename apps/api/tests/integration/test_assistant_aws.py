"""Phase 6b on AWS (moto, real OpenTofu): the assistant reads logs, metrics, and the database
through the worker's AWS session, and approved proposals become a real ECS rollback and a real
RDS change plan. The model is a fake that returns scripted tool calls."""

from __future__ import annotations

import asyncio
from typing import Any

from tests.integration.test_ecs_deployments import ENV_URL, E, aws, pytestmark, run_on_aws
from tests.integration.test_postgres import plan_pg, stacks

__all__ = ["pytestmark"]
CHAT = f"{ENV_URL}/assistant"


async def ask(e: E, question: str) -> dict[str, Any]:
    r = await e.api.post(f"{CHAT}/conversations", e.owner, json={"question": question})
    assert r.status_code == 202, r.text
    for _ in range(600):
        got: dict[str, Any] = (
            await e.api.get(f"{CHAT}/conversations/{r.json()['id']}", e.owner)
        ).json()
        if got["turns"][-1]["status"] in ("succeeded", "failed"):
            return got
        await asyncio.sleep(0.1)
    raise AssertionError("the assistant did not finish")


async def test_assistant_reads_aws_and_approved_proposals_run(e: E) -> None:
    await e.db.execute("UPDATE cloud_connections SET template_version = '5c-1'")
    await e.api.patch("/orgs/acme", e.owner, json={"ai_enabled": True})
    await run_on_aws(e)
    for marker in ("one", "two"):
        d = await e.deploy(build_id=await e.build(marker=marker))
        assert d["status"] == "succeeded", d
    await plan_pg(e)
    rds = aws(e.moto, "rds")
    [inst] = (await asyncio.to_thread(rds.describe_db_instances))["DBInstances"]
    assert inst["DBInstanceClass"] == "db.t4g.micro"

    e.llm.script = [
        [("read_logs", {"minutes": 30}), ("read_metrics", {}), ("get_database", {}),
         ("get_costs", {}), ("get_vulnerabilities", {}), ("list_alerts", {})],
        [("propose_database_size",
          {"instance_class": "db.t4g.small", "storage_gb": 30, "reason": "CPU is at 95%."}),
         ("propose_rollback", {"version": 1, "reason": "v2 regressed."}),
         ("propose_database_size", {"instance_class": "db.t4g.micro", "storage_gb": 10,
                                    "reason": "shrink"})],
        "I proposed a bigger database and a rollback.",
    ]  # fmt: skip
    conv = await ask(e, "Why is the app slow?")
    [turn] = conv["turns"]
    assert turn["status"] == "succeeded", turn
    calls = [(c["name"], c["ok"]) for c in turn["tool_calls"]]
    assert calls[:8] == [
        ("read_logs", True), ("read_metrics", True), ("get_database", True), ("get_costs", True),
        ("get_vulnerabilities", True), ("list_alerts", True), ("propose_database_size", True),
        ("propose_rollback", True),
    ]  # fmt: skip
    assert len(calls) == 8  # the 9th call is over the per-question budget and is not run
    summaries = {c["name"]: c["summary"] for c in turn["tool_calls"]}
    assert summaries["get_database"] == "db.t4g.micro, 20 GB"
    assert summaries["read_metrics"].endswith("metric series")  # CloudWatch, through the role
    tool_results = [m["content"] for m in e.llm.requests[1]["messages"] if m["role"] == "tool"]
    assert '"source":"cloudwatch"' in tool_results[0]  # logs from CloudWatch Logs
    over = [m["content"] for m in e.llm.requests[2]["messages"] if m["role"] == "tool"][-1]
    assert "No more tool calls" in over

    props = {p["kind"]: p for p in conv["proposals"]}
    db = props["database_size"]
    assert db["payload"] == {
        "instance_class": "db.t4g.small", "storage_gb": 30, "engine_version": "17",
        "previous": {"instance_class": "db.t4g.micro", "storage_gb": 20},
    }  # fmt: skip
    assert db["permission"] == "infra:write"

    # Approving the database change starts a plan, which still needs its own approval.
    r = await e.api.post(f"{CHAT}/proposals/{db['id']}/approve", e.owner)
    assert r.status_code == 200, r.text
    plan_id = r.json()["result"]["plan_id"]
    plan = await e.settle(plan_id)
    assert plan["status"] == "awaiting_approval", plan
    [inst] = (await asyncio.to_thread(rds.describe_db_instances))["DBInstances"]
    assert inst["DBInstanceClass"] == "db.t4g.micro"  # nothing changed yet
    ok = await e.api.post(
        f"/orgs/acme/infra/plans/{plan_id}/approve", e.owner,
        json={"confirm": plan["stack_name"]},
    )  # fmt: skip
    assert ok.status_code == 200, ok.text
    assert (await e.settle(plan_id, ("applied", "failed")))["status"] == "applied"
    [inst] = (await asyncio.to_thread(rds.describe_db_instances))["DBInstances"]
    assert (inst["DBInstanceClass"], inst["AllocatedStorage"]) == ("db.t4g.small", 30)
    assert (await stacks(e))["postgres"]["spec"]["instance_class"] == "db.t4g.small"

    # Approving the rollback runs a normal ECS deployment as the approver.
    rb = props["rollback"]
    r = await e.api.post(f"{CHAT}/proposals/{rb['id']}/approve", e.owner)
    assert r.status_code == 200, r.text
    dep_id = r.json()["result"]["deployment_id"]
    for _ in range(1200):
        dep = (await e.api.get(f"{ENV_URL}/deployments/{dep_id}", e.owner)).json()
        if dep["status"] in ("succeeded", "failed"):
            break
        await asyncio.sleep(0.1)
    assert (dep["kind"], dep["status"]) == ("rollback", "succeeded"), dep
    assert (await e.status())["live_release"]["version"] == 1

    # An app-size proposal (admins only: it changes the bill) applies from the next deployment.
    e.llm.script = [
        [("environment_status", {}), ("list_plans", {}),
         ("propose_app_size", {"size": "medium", "tasks": 2, "reason": "CPU is saturated."})],
        "Proposed a bigger app.",
    ]  # fmt: skip
    conv = await ask(e, "Is the app too small?")
    status_result = next(
        m["content"] for m in e.llm.requests[-1]["messages"] if m["role"] == "tool"
    )
    assert "small (0.25 vCPU, 512 MiB) x 1" in status_result
    plans = conv["turns"][0]["tool_calls"][1]
    assert (plans["name"], plans["ok"]) == ("list_plans", True)
    assert plans["summary"].endswith("plans, 0 failed")  # service and database plans
    assert not plans["summary"].startswith("0 ")
    [p] = conv["proposals"]
    assert p["payload"] == {
        "size": "medium", "tasks": 2, "cpu": 512, "memory_mib": 1024,
        "previous": {"size": "small", "tasks": 1},
    }  # fmt: skip
    r = await e.api.post(f"{CHAT}/proposals/{p['id']}/approve", e.owner)
    assert r.status_code == 200, r.text
    env = (await e.api.get(ENV_URL, e.owner)).json()
    assert (env["app_size"], env["app_tasks"]) == ("medium", 2)
    d = await e.deploy(build_id=await e.build(marker="sized"))
    assert d["status"] == "succeeded", d
    ecs = aws(e.moto, "ecs")
    s = await stacks(e)
    svc = (
        await asyncio.to_thread(
            ecs.describe_services, cluster=s["service"]["spec"]["cluster_arn"],
            services=[s["service"]["outputs"]["service_name"]],
        )
    )["services"][0]  # fmt: skip
    td = (
        await asyncio.to_thread(ecs.describe_task_definition, taskDefinition=svc["taskDefinition"])
    )["taskDefinition"]
    assert (td["cpu"], td["memory"], svc["desiredCount"]) == ("512", "1024", 2)
