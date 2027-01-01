"""Phase 5f: costs from Cost Explorer (moto returns results the test queues), attribution to
environments, and a budget alert. Not verified against real AWS billing data."""

from __future__ import annotations

import asyncio
import json
import ssl
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

from tests.helpers.receivers import SmtpServer, wait_until
from tests.integration.ecs_fixtures import SMTP_PORT
from tests.integration.test_ecs_deployments import ENV_URL, E, pytestmark, run_on_aws

__all__ = ["pytestmark"]


def group(stack: str, amount: float) -> dict[str, Any]:
    return {"Keys": [f"nimbora-stack${stack}"],
            "Metrics": {"UnblendedCost": {"Amount": str(amount), "Unit": "USD"}}}  # fmt: skip


async def queue(e: E, ca: Path, days: list[dict[str, Any]]) -> None:
    async with httpx.AsyncClient(verify=ssl.create_default_context(cafile=str(ca))) as http:
        r = await http.post(
            f"{e.moto}/moto-api/static/ce/cost-and-usage-results",
            json={"results": [{"ResultsByTime": days, "DimensionValueAttributes": []}]},
        )
        r.raise_for_status()


async def refresh(e: E) -> dict[str, Any]:
    r = await e.api.post(f"/orgs/acme/cloud/connections/{e.connection_id}/cost-refreshes", e.owner)
    assert r.status_code == 202, r.text
    for _ in range(300):
        got: dict[str, Any] = (await e.api.get("/orgs/acme/costs", e.owner)).json()
        conn = got["connections"][0]
        if conn["status"] in ("ok", "failed"):
            return conn
        await asyncio.sleep(0.1)
    raise AssertionError("refresh did not finish")


async def test_costs_per_environment_and_budget_alert(
    e: E, moto_ca: tuple[Path, Path, Path]
) -> None:
    await run_on_aws(e)
    stacks = {r["kind"]: r["id"] for r in await e.db.fetch("SELECT kind, id FROM infra_stacks")}
    service, network = stacks["service"].hex, stacks["network"].hex

    # The role predates costs.
    r = await e.api.post(f"/orgs/acme/cloud/connections/{e.connection_id}/cost-refreshes", e.owner)
    assert r.status_code == 409
    assert "5f-1" in r.json()["detail"]
    await e.db.execute("UPDATE cloud_connections SET template_version = '5f-1'")

    today = datetime.now(UTC).date()
    first = today.replace(day=1)
    last_month = first - timedelta(days=1)
    days = [
        {"TimePeriod": {"Start": last_month.isoformat(), "End": first.isoformat()}, "Estimated": False,
         "Groups": [group(service, 40.0), group(network, 20.0)]},
        {"TimePeriod": {"Start": first.isoformat(), "End": today.isoformat()}, "Estimated": True,
         "Groups": [group(service, 12.5), group(network, 6.25), group("", 3.0),
                    group("0" * 32, 1.0)]},  # a tag value that is not one of this org's stacks
    ]  # fmt: skip
    await queue(e, moto_ca[0], days)
    conn = await refresh(e)
    assert conn["status"] == "ok", conn
    assert conn["tag_status"] in ("unknown", "inactive", "active")  # moto has no tag API
    assert (conn["month_to_date"], conn["previous_month"]) == (22.75, 60.0)
    [env] = conn["environments"]
    assert (env["project"], env["environment"]) == ("web", "production")
    assert (env["month_to_date"], env["previous_month"]) == (12.5, 40.0)
    assert [(s["name"], s["month_to_date"]) for s in conn["shared"]] == [
        ("network-eu-west-1", 6.25)
    ]
    assert conn["unattributed_month_to_date"] == 4.0

    got = (await e.api.get(f"{ENV_URL}/costs", e.owner)).json()
    assert (got["available"], got["month_to_date"], got["estimated"]) == (True, 12.5, True)
    assert got["daily"] == [[first.isoformat(), 12.5]]

    again = await e.api.post(
        f"/orgs/acme/cloud/connections/{e.connection_id}/cost-refreshes", e.owner
    )
    assert again.status_code == 409  # at most once an hour (Cost Explorer charges per request)
    dev = await e.api.add_member(e.owner, "acme", "dev@example.com", "developer")
    assert (await e.api.get(f"{ENV_URL}/costs", dev)).status_code == 200
    assert (
        await e.api.post(f"/orgs/acme/cloud/connections/{e.connection_id}/cost-refreshes", dev)
    ).status_code == 403

    # A budget: month-to-date cost above 10 fires at the next check, by email.
    me = (await e.api.me(e.owner))["id"]
    ch = (
        await e.api.post(
            "/orgs/acme/notification-channels", e.owner,
            json={"kind": "email", "name": "Finance", "recipients": [me]},
        )
    ).json()["channel"]  # fmt: skip
    rule = await e.api.post(
        f"{ENV_URL}/alerts", e.owner,
        json={"name": "Budget", "metric": "cost", "threshold": 10, "channel_ids": [ch["id"]]},
    )  # fmt: skip
    assert rule.status_code == 201, rule.text
    assert rule.json()["description"] == "Cost this month above 10 (in the account's currency)"
    async with SmtpServer(moto_ca[1], moto_ca[2], port=SMTP_PORT) as smtp:
        fired = await e.temporal.execute_workflow(
            "CheckAllAlerts", id=f"alerts-{uuid.uuid4().hex[:8]}", task_queue=e.task_queue
        )
        assert fired == 1
        await wait_until(lambda: len(smtp.mails) == 1)
        body = smtp.mails[0].message.get_payload(decode=True).decode()  # type: ignore[union-attr]
        assert "Cost this month above 10 (in the account's currency) (now 12.50)" in body
    rows = await e.db.fetch("SELECT stack_key, stack_kind, environment_id FROM cost_entries")
    assert {(r["stack_kind"], r["environment_id"] is not None) for r in rows} == {
        ("service", True), ("network", False), (None, False),
    }  # fmt: skip
    assert json.dumps([dict(r) for r in rows], default=str)  # stored rows are plain data
