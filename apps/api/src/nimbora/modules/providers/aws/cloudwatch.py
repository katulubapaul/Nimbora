"""Worker only: app logs (CloudWatch Logs) and metrics (CloudWatch) for environments on AWS."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError


class CloudWatchError(Exception):
    """Messages are safe to show."""


@dataclass(frozen=True, slots=True)
class LogLine:
    time: str
    stream: str
    message: str


@dataclass(frozen=True, slots=True)
class Series:
    name: str
    label: str
    unit: str
    points: list[tuple[str, float]]


def _code(exc: ClientError) -> str:
    return str(exc.response.get("Error", {}).get("Code", ""))


def _wrap(exc: Exception, what: str) -> CloudWatchError:
    if isinstance(exc, ClientError):
        code = _code(exc)
        if code in ("AccessDeniedException", "AccessDenied"):
            return CloudWatchError(
                f"The AWS role may not read {what}. Update the CloudFormation stack with the "
                "current template, then verify the connection again."
            )
        if code == "ResourceNotFoundException":
            return CloudWatchError(f"No {what} yet.")
        return CloudWatchError(f"CloudWatch refused to return {what} ({code or 'error'}).")
    return CloudWatchError("Nimbora could not reach CloudWatch. Try again.")


def _iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, UTC).isoformat().replace("+00:00", "Z")


def filter_pattern(text: str) -> str | None:
    """A CloudWatch pattern matching ``text`` as a literal term. Callers reject double quotes."""
    text = text.strip()
    if '"' in text:
        raise CloudWatchError("Searches cannot contain double quotes.")
    return f'"{text}"' if text else None


_FIRST_WINDOW = timedelta(minutes=5)
_MAX_PAGES = 10  # per time window


def _window(logs: Any, base: dict[str, Any], start_ms: int, end_ms: int) -> tuple[list[Any], bool]:
    """Events in [start, end), oldest first. True if the page cap cut it short."""
    kwargs = {**base, "startTime": start_ms, "endTime": end_ms}
    events: list[Any] = []
    for _ in range(_MAX_PAGES):
        out = logs.filter_log_events(**kwargs)
        events += out.get("events", [])
        token = out.get("nextToken")
        if not token:
            return events, False
        kwargs["nextToken"] = token
    return events, True


def read_logs(
    logs: Any, *, group: str, since: datetime, limit: int, search: str, max_bytes: int,
    now: datetime | None = None,
) -> tuple[list[LogLine], bool]:  # fmt: skip
    """The newest ``limit`` events since ``since``, oldest first. True if older ones exist.

    FilterLogEvents reads forward in time, so this walks backwards from now in windows that
    double in size, stopping once it has enough lines.
    """
    base: dict[str, Any] = {"logGroupName": group, "limit": 10_000}
    pattern = filter_pattern(search)
    if pattern:
        base["filterPattern"] = pattern
    floor = int(since.timestamp() * 1000)
    end = int((now or datetime.now(UTC)).timestamp() * 1000) + 1
    step = int(_FIRST_WINDOW.total_seconds() * 1000)
    events: list[Any] = []
    truncated = False
    try:
        while end > floor and len(events) < limit:
            start = max(floor, end - step)
            chunk, cut = _window(logs, base, start, end)
            if cut:  # a very busy window: keep its newest part of what was read
                truncated = True
            events = chunk + events
            end, step = start, step * 2
    except (ClientError, BotoCoreError) as exc:
        raise _wrap(exc, "logs") from exc
    if end > floor:
        truncated = True
    if len(events) > limit:
        events, truncated = events[-limit:], True
    lines: list[LogLine] = []
    size = 0
    for e in reversed(events):  # keep the newest within the byte budget
        msg = str(e.get("message", "")).rstrip("\n")
        size += len(msg.encode())
        if size > max_bytes:
            truncated = True
            break
        parts = str(e.get("logStreamName", "")).split("/")
        stream = f"task {parts[-1][:8]}" if len(parts) >= 3 else (parts[0] or "app")
        lines.append(LogLine(_iso(int(e.get("timestamp", 0))), stream, msg))
    lines.reverse()
    return lines, truncated


@dataclass(frozen=True, slots=True)
class MetricSpec:
    name: str
    label: str
    unit: str
    namespace: str
    metric: str
    stat: str
    dimensions: dict[str, str]


def ecs_metrics(
    *, cluster_arn: str, service: str, load_balancer_arn: str, target_group_arn: str
) -> list[MetricSpec]:
    cluster = cluster_arn.rsplit("/", 1)[-1]
    ecs = {"ClusterName": cluster, "ServiceName": service}
    specs = [
        MetricSpec("cpu", "CPU", "Percent", "AWS/ECS", "CPUUtilization", "Average", ecs),
        MetricSpec("memory", "Memory", "Percent", "AWS/ECS", "MemoryUtilization", "Average", ecs),
    ]
    if load_balancer_arn and target_group_arn:
        alb = {
            "LoadBalancer": load_balancer_arn.split(":loadbalancer/", 1)[-1],
            "TargetGroup": target_group_arn.rsplit(":", 1)[-1],
        }
        specs += [
            MetricSpec("requests", "Requests", "Count", "AWS/ApplicationELB", "RequestCount",
                       "Sum", alb),
            MetricSpec("errors_5xx", "Server errors (5xx)", "Count", "AWS/ApplicationELB",
                       "HTTPCode_Target_5XX_Count", "Sum", alb),
            MetricSpec("latency", "Response time", "Seconds", "AWS/ApplicationELB",
                       "TargetResponseTime", "Average", alb),
        ]  # fmt: skip
    return specs


def site_metrics(distribution_id: str) -> list[MetricSpec]:
    cf = {"DistributionId": distribution_id, "Region": "Global"}
    return [
        MetricSpec("requests", "Requests", "Count", "AWS/CloudFront", "Requests", "Sum", cf),
        MetricSpec("errors_4xx", "Client errors", "Percent", "AWS/CloudFront", "4xxErrorRate",
                   "Average", cf),
        MetricSpec("errors_5xx", "Server errors", "Percent", "AWS/CloudFront", "5xxErrorRate",
                   "Average", cf),
    ]  # fmt: skip


def period_for(window: timedelta) -> int:
    """About 60 points per chart, in whole minutes (CloudWatch's standard resolution)."""
    return max(60, int(window.total_seconds() // 60) // 60 * 60)


def read_metrics(
    cw: Any, specs: list[MetricSpec], *, end: datetime, window: timedelta
) -> list[Series]:
    period = period_for(window)
    queries = [
        {
            "Id": f"m{i}",
            "MetricStat": {
                "Metric": {
                    "Namespace": s.namespace,
                    "MetricName": s.metric,
                    "Dimensions": [{"Name": k, "Value": v} for k, v in s.dimensions.items()],
                },
                "Period": period,
                "Stat": s.stat,
            },
            "ReturnData": True,
        }
        for i, s in enumerate(specs)
    ]
    try:
        out = cw.get_metric_data(
            MetricDataQueries=queries,
            StartTime=end - window,
            EndTime=end,
            ScanBy="TimestampAscending",
        )
    except (ClientError, BotoCoreError) as exc:
        raise _wrap(exc, "metrics") from exc
    by_id = {r["Id"]: r for r in out.get("MetricDataResults", [])}
    series = []
    for i, s in enumerate(specs):
        r = by_id.get(f"m{i}", {})
        points = sorted(
            (t.astimezone(UTC).isoformat().replace("+00:00", "Z"), round(float(v), 4))
            for t, v in zip(r.get("Timestamps", []), r.get("Values", []), strict=False)
        )
        series.append(Series(s.name, s.label, s.unit, points))
    return series


# --- alerts (Phase 5d): one value aggregated over the rule's duration --------------------------


def alert_spec(
    metric: str, *, kind: str, cluster_arn: str = "", service: str = "",
    load_balancer_arn: str = "", target_group_arn: str = "", distribution_id: str = "",
) -> MetricSpec | None:  # fmt: skip
    """The CloudWatch metric behind an alert rule, or None if the target cannot measure it."""
    if kind == "site":
        if metric != "errors_5xx" or not distribution_id:
            return None
        return site_metrics(distribution_id)[2]  # 5xx error rate, percent
    specs = {
        s.name: s
        for s in ecs_metrics(
            cluster_arn=cluster_arn, service=service, load_balancer_arn=load_balancer_arn,
            target_group_arn=target_group_arn,
        )
    }  # fmt: skip
    if metric == "down":
        requests = specs.get("requests")
        if requests is None:
            return None
        return MetricSpec(
            "down", "Healthy targets", "Count", "AWS/ApplicationELB", "HealthyHostCount",
            "Minimum", requests.dimensions,
        )  # fmt: skip
    return specs.get(metric)


def read_value(cw: Any, spec: MetricSpec, *, end: datetime, minutes: int) -> float | None:
    """The statistic over the last ``minutes`` as one datapoint, or None without data."""
    period = minutes * 60
    query = {
        "Id": "m0",
        "MetricStat": {
            "Metric": {
                "Namespace": spec.namespace,
                "MetricName": spec.metric,
                "Dimensions": [{"Name": k, "Value": v} for k, v in spec.dimensions.items()],
            },
            "Period": period,
            "Stat": spec.stat,
        },
        "ReturnData": True,
    }
    try:
        out = cw.get_metric_data(
            MetricDataQueries=[query], StartTime=end - timedelta(seconds=period), EndTime=end,
            ScanBy="TimestampDescending",
        )  # fmt: skip
    except (ClientError, BotoCoreError) as exc:
        raise _wrap(exc, "metrics") from exc
    values = [r.get("Values") or [] for r in out.get("MetricDataResults", [])]
    flat = [float(v) for vs in values for v in vs]
    if not flat:
        return None
    if spec.stat == "Sum":
        return sum(flat)
    if spec.stat == "Minimum":
        return min(flat)
    if spec.stat == "Maximum":
        return max(flat)
    return sum(flat) / len(flat)
