from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

LogRange = Literal["15m", "1h", "6h", "24h"]
MetricWindow = Literal["1h", "6h", "24h", "7d"]
RANGE_SECONDS = {"15m": 900, "1h": 3600, "6h": 6 * 3600, "24h": 24 * 3600, "7d": 7 * 24 * 3600}


class LogLineOut(BaseModel):
    time: str  # RFC 3339, UTC
    stream: str  # stdout / stderr locally; the ECS task on AWS
    message: str


class LogsOut(BaseModel):
    source: Literal["docker", "cloudwatch", "none"]
    available: bool
    reason: str | None  # why there are no logs to show, if not available
    lines: list[LogLineOut]
    truncated: bool  # older lines exist beyond the limit or size budget


class SeriesOut(BaseModel):
    name: str
    label: str
    unit: str
    points: list[tuple[str, float]]


class UsageOut(BaseModel):
    cpu_percent: float | None
    memory_bytes: int | None
    memory_limit_bytes: int | None
    pids: int | None


class MetricsOut(BaseModel):
    source: Literal["docker", "cloudwatch", "none"]
    available: bool
    reason: str | None
    window: str
    series: list[SeriesOut]  # AWS: CloudWatch time series
    current: UsageOut | None  # local: one sample from Docker (no history kept yet)
