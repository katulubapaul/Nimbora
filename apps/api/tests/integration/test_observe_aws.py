"""Phase 5c on AWS: app logs from CloudWatch Logs and metrics from CloudWatch (moto).

moto stores what is written to it; ECS and the load balancer do not emit anything there, so the
test writes the log events and datapoints AWS would. Not verified against real AWS.
"""

from __future__ import annotations

import asyncio
import json
import time
from datetime import UTC, datetime, timedelta

from tests.integration.test_ecs_deployments import ENV_URL, E, aws, pytestmark, run_on_aws

__all__ = ["pytestmark"]


async def test_logs_and_metrics_of_an_app_on_ecs(e: E) -> None:
    await run_on_aws(e)
    stack = await e.db.fetchrow("SELECT spec, outputs FROM infra_stacks WHERE kind = 'service'")
    assert stack is not None
    spec, out = (json.loads(v) if isinstance(v, str) else v for v in stack)

    logs = aws(e.moto, "logs")
    stream = "app/app/0123456789abcdef0123456789abcdef"
    await asyncio.to_thread(
        logs.create_log_stream, logGroupName=out["log_group"], logStreamName=stream
    )
    now_ms = int(time.time() * 1000)
    await asyncio.to_thread(
        logs.put_log_events, logGroupName=out["log_group"], logStreamName=stream,
        logEvents=[
            {"timestamp": now_ms - 2000, "message": "listening on :8080"},
            {"timestamp": now_ms - 1000, "message": "ERROR database unreachable"},
            {"timestamp": now_ms, "message": "GET / 200"},
        ],
    )  # fmt: skip
    r = await e.api.get(f"{ENV_URL}/logs", e.owner)
    assert r.status_code == 200, r.text
    got = r.json()
    assert (got["source"], got["available"]) == ("cloudwatch", True)
    assert [x["message"] for x in got["lines"]] == [
        "listening on :8080", "ERROR database unreachable", "GET / 200",
    ]  # fmt: skip
    assert got["lines"][0]["stream"] == "task 01234567"
    found = (await e.api.get(f"{ENV_URL}/logs", e.owner, params={"search": "ERROR"})).json()
    assert [x["message"] for x in found["lines"]] == ["ERROR database unreachable"]
    few = (await e.api.get(f"{ENV_URL}/logs", e.owner, params={"limit": 2})).json()
    assert [x["message"] for x in few["lines"]] == ["ERROR database unreachable", "GET / 200"]
    assert few["truncated"] is True

    # Metrics need template 5c-1 (cloudwatch:GetMetricData).
    old = (await e.api.get(f"{ENV_URL}/metrics", e.owner)).json()
    assert old["available"] is False and "5c-1" in old["reason"]  # noqa: PT018
    await e.db.execute("UPDATE cloud_connections SET template_version = '5c-1'")
    cw = aws(e.moto, "cloudwatch")
    cluster = spec["cluster_arn"].rsplit("/", 1)[-1]
    start = datetime.now(UTC) - timedelta(minutes=10)
    await asyncio.to_thread(
        cw.put_metric_data, Namespace="AWS/ECS",
        MetricData=[
            {"MetricName": "CPUUtilization", "Value": v, "Unit": "Percent",
             "Timestamp": start + timedelta(minutes=i),
             "Dimensions": [{"Name": "ClusterName", "Value": cluster},
                            {"Name": "ServiceName", "Value": out["service_name"]}]}
            for i, v in enumerate((12.5, 30.0, 18.0))
        ],
    )  # fmt: skip
    m = (await e.api.get(f"{ENV_URL}/metrics", e.owner, params={"window": "1h"})).json()
    assert (m["source"], m["available"], m["window"]) == ("cloudwatch", True, "1h")
    series = {s["name"]: s for s in m["series"]}
    assert set(series) == {"cpu", "memory", "requests", "errors_5xx", "latency"}
    assert [p[1] for p in series["cpu"]["points"]] == [12.5, 30.0, 18.0]
    assert series["cpu"]["unit"] == "Percent"
    assert series["requests"]["points"] == []  # nothing written: an empty chart, not an error
    assert (
        await e.api.get(f"{ENV_URL}/metrics", e.owner, params={"window": "1y"})
    ).status_code == 422


async def test_static_sites_have_metrics_but_no_logs(e: E) -> None:
    await e.db.execute("UPDATE cloud_connections SET template_version = '5c-1'")
    await e.run_plan(
        "/orgs/acme/infra/site-plans",
        {"connection_id": e.connection_id, "project": "web", "environment": "production"},
    )
    got = (await e.api.get(f"{ENV_URL}/logs", e.owner)).json()
    assert (got["available"], got["source"]) == (False, "none")
    assert "no server" in got["reason"]
    m = (await e.api.get(f"{ENV_URL}/metrics", e.owner)).json()
    assert m["available"] is True
    assert {s["name"] for s in m["series"]} == {"requests", "errors_4xx", "errors_5xx"}
