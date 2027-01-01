"""Phase 5d on AWS: alert rules evaluated from CloudWatch (moto), notified by email (a local
SMTP server with STARTTLS). Not verified against real AWS."""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

from tests.helpers.receivers import SmtpServer, wait_until
from tests.integration.ecs_fixtures import SMTP_PORT
from tests.integration.test_ecs_deployments import ENV_URL, E, aws, pytestmark, run_on_aws

__all__ = ["pytestmark"]
ALERTS = f"{ENV_URL}/alerts"


async def check(e: E) -> int:
    fired: int = await e.temporal.execute_workflow(
        "CheckAllAlerts", id=f"alerts-{uuid.uuid4().hex[:8]}", task_queue=e.task_queue
    )
    return fired


async def test_ecs_alerts_by_email(e: E, moto_ca: tuple[Path, Path, Path]) -> None:
    await run_on_aws(e)
    await e.db.execute("UPDATE cloud_connections SET template_version = '5c-1'")
    me = (await e.api.me(e.owner))["id"]
    ch = (
        await e.api.post(
            "/orgs/acme/notification-channels", e.owner,
            json={"kind": "email", "name": "Team", "recipients": [me]},
        )
    ).json()["channel"]  # fmt: skip
    errors = (await e.api.post(ALERTS, e.owner, json={
        "name": "Errors", "metric": "errors_5xx", "threshold": 5, "duration_minutes": 5,
        "channel_ids": [ch["id"]]})).json()  # fmt: skip
    slow = (await e.api.post(ALERTS, e.owner, json={
        "name": "Slow", "metric": "latency", "threshold": 1, "duration_minutes": 5,
        "channel_ids": [ch["id"]]})).json()  # fmt: skip

    d = await e.deploy(build_id=await e.build(marker="alerts"))
    assert d["status"] == "succeeded", d
    stack = await e.db.fetchrow("SELECT spec, outputs FROM infra_stacks WHERE kind = 'service'")
    assert stack is not None
    spec, out = (json.loads(v) if isinstance(v, str) else v for v in stack)
    alb = {
        "LoadBalancer": spec["load_balancer_arn"].split(":loadbalancer/", 1)[1],
        "TargetGroup": out["target_group_arn"].rsplit(":", 1)[1],
    }

    # No 5xx datapoints means zero errors; no latency datapoints means "no data" (unchanged).
    assert await check(e) == 0
    rules = {r["name"]: r for r in (await e.api.get(ALERTS, e.owner)).json()["rules"]}
    assert (rules["Errors"]["last_value"], rules["Errors"]["last_error"]) == (0.0, None)
    assert rules["Slow"]["last_value"] is None

    cw = aws(e.moto, "cloudwatch")
    now = datetime.now(UTC)
    await asyncio.to_thread(
        cw.put_metric_data, Namespace="AWS/ApplicationELB",
        MetricData=[
            {"MetricName": "HTTPCode_Target_5XX_Count", "Value": v, "Unit": "Count",
             "Timestamp": now - timedelta(minutes=m),
             "Dimensions": [{"Name": k, "Value": x} for k, x in alb.items()]}
            for m, v in ((1, 4.0), (2, 3.0))
        ],
    )  # fmt: skip
    async with SmtpServer(moto_ca[1], moto_ca[2], port=SMTP_PORT) as smtp:
        assert await check(e) == 1  # 7 errors in 5 minutes > 5: fires at once (aggregated)
        await wait_until(lambda: len(smtp.mails) == 1)
        mail = smtp.mails[0]
        assert (mail.tls, mail.user, mail.recipients) == (True, "nimbora", ["owner@example.com"])
        assert mail.message["Subject"] == "[Nimbora] FIRING: Errors (web/production)"
        body = mail.message.get_payload(decode=True).decode()  # type: ignore[union-attr]
        assert "Server errors above 5 responses for 5 min (now 7)" in body

        await e.api.patch(f"{ALERTS}/{errors['id']}", e.owner, json={"threshold": 10})
        assert await check(e) == 1  # 7 <= 10: resolved
        await wait_until(lambda: len(smtp.mails) == 2)
        assert smtp.mails[1].message["Subject"].startswith("[Nimbora] RESOLVED: Errors")

    got = (await e.api.get(ALERTS, e.owner)).json()
    assert [(x["rule_name"], x["state"]) for x in got["events"]] == [
        ("Errors", "resolved"), ("Errors", "firing"),
    ]  # fmt: skip
    assert slow["state"] == "ok"
    # A role older than 5c-1 cannot read metrics: the rule says why instead of changing state.
    await e.db.execute("UPDATE cloud_connections SET template_version = '5b-1'")
    await check(e)
    rules = {r["name"]: r for r in (await e.api.get(ALERTS, e.owner)).json()["rules"]}
    assert "5c-1" in rules["Errors"]["last_error"]
