"""Reading CloudWatch Logs newest-first with a fake client that behaves like FilterLogEvents."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from nimbora.modules.providers.aws import cloudwatch

NOW = datetime(2027, 1, 1, 12, 0, tzinfo=UTC)


class FakeLogs:
    """Events oldest first, paginated like the real API (page size = ``limit``)."""

    def __init__(self, events: list[dict[str, Any]]) -> None:
        self.events = events
        self.calls = 0

    def filter_log_events(self, **kw: Any) -> dict[str, Any]:
        self.calls += 1
        match = [
            e for e in self.events
            if kw["startTime"] <= e["timestamp"] < kw["endTime"]
            and (not kw.get("filterPattern") or kw["filterPattern"].strip('"') in e["message"])
        ]  # fmt: skip
        offset = int(kw.get("nextToken") or 0)
        page = match[offset : offset + kw["limit"]]
        more = offset + kw["limit"] < len(match)
        return {"events": page, **({"nextToken": str(offset + kw["limit"])} if more else {})}


def ms(t: datetime) -> int:
    return int(t.timestamp() * 1000)


def busy_hour() -> list[dict[str, Any]]:
    """One event per second for an hour."""
    start = NOW - timedelta(hours=1)
    return [
        {"timestamp": ms(start + timedelta(seconds=i)), "message": f"line {i}",
         "logStreamName": "app/app/abcdef0123456789"}
        for i in range(3600)
    ]  # fmt: skip


def test_returns_the_newest_lines_not_the_oldest() -> None:
    fake = FakeLogs(busy_hour())
    lines, truncated = cloudwatch.read_logs(
        fake, group="g", since=NOW - timedelta(hours=1), limit=100, search="",
        max_bytes=1 << 20, now=NOW,
    )  # fmt: skip
    assert [x.message for x in lines] == [f"line {i}" for i in range(3500, 3600)]
    assert truncated is True
    assert lines[0].stream == "task abcdef01"
    assert fake.calls == 1  # the first five minutes were enough


def test_widens_the_window_until_it_has_enough_or_reaches_the_start() -> None:
    events = busy_hour()[:10]  # only the first ten seconds of the hour
    fake = FakeLogs(events)
    lines, truncated = cloudwatch.read_logs(
        fake, group="g", since=NOW - timedelta(hours=1), limit=100, search="",
        max_bytes=1 << 20, now=NOW,
    )  # fmt: skip
    assert len(lines) == 10 and truncated is False  # noqa: PT018
    assert fake.calls <= 5  # 5, 10, 20, 40 minutes, then the rest of the hour


def test_search_and_byte_budget() -> None:
    fake = FakeLogs(busy_hour())
    lines, _ = cloudwatch.read_logs(
        fake, group="g", since=NOW - timedelta(hours=1), limit=10, search="line 12",
        max_bytes=1 << 20, now=NOW,
    )  # fmt: skip
    assert all("line 12" in x.message for x in lines)
    small, truncated = cloudwatch.read_logs(
        fake, group="g", since=NOW - timedelta(hours=1), limit=1000, search="",
        max_bytes=100, now=NOW,
    )  # fmt: skip
    assert truncated is True
    assert sum(len(x.message) for x in small) <= 100
    assert small[-1].message == "line 3599"
    with pytest.raises(cloudwatch.CloudWatchError, match="double quotes"):
        cloudwatch.filter_pattern('a"b')


def test_metric_queries() -> None:
    specs = cloudwatch.ecs_metrics(
        cluster_arn="arn:aws:ecs:eu-west-1:123456789012:cluster/nimbora-abc", service="svc",
        load_balancer_arn="arn:aws:elasticloadbalancing:eu-west-1:123456789012:loadbalancer/app/nimbora-abc/50dc6c495c0c9188",
        target_group_arn="arn:aws:elasticloadbalancing:eu-west-1:123456789012:targetgroup/nimbora-x/73e2d6bc24d8a067",
    )  # fmt: skip
    by = {s.name: s for s in specs}
    assert by["cpu"].dimensions == {"ClusterName": "nimbora-abc", "ServiceName": "svc"}
    assert by["requests"].dimensions == {
        "LoadBalancer": "app/nimbora-abc/50dc6c495c0c9188",
        "TargetGroup": "targetgroup/nimbora-x/73e2d6bc24d8a067",
    }
    assert cloudwatch.period_for(timedelta(hours=1)) == 60
    assert cloudwatch.period_for(timedelta(days=7)) == 10080
    assert cloudwatch.period_for(timedelta(days=7)) % 60 == 0
