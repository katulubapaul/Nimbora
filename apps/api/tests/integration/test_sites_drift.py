"""Phase 4e: static sites on S3 + CloudFront, and drift detection (real OpenTofu against moto)."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from tests.integration.test_ecs_deployments import ENV_URL, E, aws, pytestmark, run_on_aws

__all__ = ["pytestmark"]
SITE = {"project": "web", "environment": "production"}


async def host_site(e: E) -> dict[str, Any]:
    return await e.run_plan(
        "/orgs/acme/infra/site-plans", {"connection_id": e.connection_id, **SITE}
    )


async def stack(e: E, kind: str) -> dict[str, Any]:
    rows = (
        await e.api.get(f"/orgs/acme/infra/stacks?connection_id={e.connection_id}", e.owner)
    ).json()
    found: dict[str, Any] = next(
        s for s in rows if s["kind"] == kind and s["status"] != "destroyed"
    )
    return found


async def origin_path(e: E, distribution_id: str) -> str:
    cf = aws(e.moto, "cloudfront")
    d = await asyncio.to_thread(cf.get_distribution, Id=distribution_id)
    path: str = d["Distribution"]["DistributionConfig"]["Origins"]["Items"][0]["OriginPath"]
    return path


async def test_static_site_deploy_redeploy_rollback(e: E) -> None:
    plan = await host_site(e)
    assert plan["stack_name"] == "site-web-production"
    site = await stack(e, "site")
    out = site["outputs"]
    s = (await e.api.get(f"{ENV_URL}/status", e.owner)).json()
    assert (s["target"], s["deployments_enabled"]) == ("site", True)
    assert s["url"] == f"https://{out['domain_name']}/"

    s3 = aws(e.moto, "s3")
    block = (await asyncio.to_thread(s3.get_public_access_block, Bucket=out["bucket"]))[
        "PublicAccessBlockConfiguration"
    ]
    assert all(block.values())
    policy = json.loads(
        (await asyncio.to_thread(s3.get_bucket_policy, Bucket=out["bucket"]))["Policy"]
    )
    allow = next(st for st in policy["Statement"] if st["Effect"] == "Allow")
    assert allow["Principal"] == {"Service": "cloudfront.amazonaws.com"}
    assert allow["Action"] == "s3:GetObject"
    assert "AWS:SourceArn" in allow["Condition"]["StringEquals"]

    d1 = await e.deploy(build_id=await e.build(marker="one", static=True, as_index=True))
    assert d1["status"] == "succeeded", d1
    got = await asyncio.to_thread(s3.get_object, Bucket=out["bucket"], Key="releases/v1/index.html")
    assert got["Body"].read() == b"<h1>one</h1>"
    assert got["ContentType"].startswith("text/html")
    js = await asyncio.to_thread(
        s3.get_object, Bucket=out["bucket"], Key="releases/v1/assets/app.js"
    )
    assert js["ContentType"].startswith(("application/javascript", "text/javascript"))
    keys = {
        o["Key"]
        for o in (await asyncio.to_thread(s3.list_objects_v2, Bucket=out["bucket"]))["Contents"]
    }
    assert "releases/v1/etc/nginx/nginx.conf" not in keys  # only the web root is published
    assert not any("nginx.conf" in k for k in keys)
    assert await origin_path(e, out["distribution_id"]) == "/releases/v1"
    cf = aws(e.moto, "cloudfront")
    invalidations = (
        await asyncio.to_thread(cf.list_invalidations, DistributionId=out["distribution_id"])
    )["InvalidationList"]
    assert invalidations["Quantity"] >= 1

    d2 = await e.deploy(build_id=await e.build(marker="two", static=True))
    assert d2["status"] == "succeeded", d2
    assert await origin_path(e, out["distribution_id"]) == "/releases/v2"

    releases = (await e.api.get(f"{ENV_URL}/releases", e.owner)).json()["items"]
    before = len((await asyncio.to_thread(s3.list_objects_v2, Bucket=out["bucket"]))["Contents"])
    rb = await e.deploy(release_id=releases[-1]["id"])
    assert (rb["status"], rb["kind"]) == ("succeeded", "rollback")
    assert await origin_path(e, out["distribution_id"]) == "/releases/v1"
    after = len((await asyncio.to_thread(s3.list_objects_v2, Bucket=out["bucket"]))["Contents"])
    assert after == before  # files of v1 were reused, not uploaded again
    assert (await e.api.get(f"{ENV_URL}/status", e.owner)).json()["live_release"]["version"] == 1

    # An app image (no static web root) is refused for a site, and the site keeps serving v1.
    app = await e.deploy(build_id=await e.build(marker="app"))
    assert app["status"] == "failed"
    assert "no static site" in app["error"]
    assert await origin_path(e, out["distribution_id"]) == "/releases/v1"

    # A site and an ECS app are mutually exclusive; the environment outlives neither.
    ecs = await e.api.post(
        "/orgs/acme/infra/service-plans", e.owner,
        json={"connection_id": e.connection_id, "region": "eu-west-1", **SITE},
    )  # fmt: skip
    assert ecs.status_code == 409
    assert (await e.api.delete(ENV_URL, e.owner)).status_code == 409
    await e.run_plan(
        f"/orgs/acme/infra/stacks/{site['id']}/destroy-plans", {"confirm": site["name"]}
    )
    assert (await e.api.get(f"{ENV_URL}/status", e.owner)).json()["target"] == "local"


async def test_site_needs_current_role_and_excludes_ecs(e: E) -> None:
    await e.db.execute("UPDATE cloud_connections SET template_version = '4d-1'")
    old = await e.api.post(
        "/orgs/acme/infra/site-plans", e.owner, json={"connection_id": e.connection_id, **SITE}
    )
    assert old.status_code == 409
    assert "predates static sites" in old.json()["detail"]
    await e.db.execute("UPDATE cloud_connections SET template_version = '4e-1'")
    await run_on_aws(e)
    both = await e.api.post(
        "/orgs/acme/infra/site-plans", e.owner, json={"connection_id": e.connection_id, **SITE}
    )
    assert both.status_code == 409


async def check_drift(e: E, stack_id: str) -> dict[str, Any]:
    r = await e.api.post(f"/orgs/acme/infra/stacks/{stack_id}/drift-checks", e.owner)
    assert r.status_code == 202, r.text
    before = r.json()["drift_checked_at"]
    for _ in range(1200):
        got: dict[str, Any] = (
            await e.api.get(f"/orgs/acme/infra/stacks/{stack_id}", e.owner)
        ).json()
        if got["drift_checked_at"] != before:
            return got
        await asyncio.sleep(0.1)
    raise AssertionError("drift check did not finish")


async def test_drift_is_reported_not_fixed(e: E) -> None:
    await host_site(e)
    site = await stack(e, "site")
    assert site["drift_status"] == "unknown"
    clean = await check_drift(e, site["id"])
    assert (clean["drift_status"], clean["drift"], clean["drift_error"]) == ("in_sync", [], None)

    # Someone removes the bucket's public access block in the console.
    s3 = aws(e.moto, "s3")
    await asyncio.to_thread(s3.delete_public_access_block, Bucket=site["outputs"]["bucket"])
    drifted = await check_drift(e, site["id"])
    assert drifted["drift_status"] == "drifted"
    addresses = {d["address"] for d in drifted["drift"]}
    assert addresses == {"aws_s3_bucket_public_access_block.site"}, drifted["drift"]
    # Reported only: nothing was changed back, and no plan was created.
    try:
        await asyncio.to_thread(s3.get_public_access_block, Bucket=site["outputs"]["bucket"])
        restored = True
    except Exception:
        restored = False
    assert restored is False
    assert site["open_plan_id"] is None
    actions = [r["action"] for r in await e.db.fetch("SELECT action FROM audit_events ORDER BY id")]
    assert actions.count("infra.drift_detected") == 1

    # Applying the stack again repairs it, and the next check is clean.
    await e.run_plan(f"/orgs/acme/infra/stacks/{site['id']}/replans", {})
    assert (await check_drift(e, site["id"]))["drift_status"] == "in_sync"

    # The scheduled sweep covers every applied stack (network from the fixture, and the site).
    count = await e.temporal.execute_workflow(
        "CheckAllDrift", id="drift-all-test", task_queue=e.task_queue, result_type=int
    )
    assert count == 2
    network = await stack(e, "network")
    assert network["drift_status"] == "in_sync", network["drift"]

    dev = await e.api.add_member(e.owner, "acme", "dev@example.com", "developer")
    assert (
        await e.api.post(f"/orgs/acme/infra/stacks/{site['id']}/drift-checks", dev)
    ).status_code == 403
