"""What alert rules mean, and how a measured value changes a rule's state. Pure functions."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

MAX_RULES_PER_ENVIRONMENT = 20

# Which metrics each target can measure: local Docker, ECS ("service"), static site ("site").
SUPPORTED: dict[str, tuple[str, ...]] = {
    "local": ("down", "cpu", "memory", "vulnerabilities"),
    "service": ("down", "cpu", "memory", "errors_5xx", "latency", "cost", "vulnerabilities"),
    "site": ("errors_5xx", "cost", "vulnerabilities"),
}
# Evaluated from Nimbora's own records (costs read from AWS, image scans), not measured live.
RECORDED = ("cost", "vulnerabilities")

LABELS = {
    "down": "App is down",
    "cpu": "CPU above",
    "memory": "Memory above",
    "errors_5xx": "Server errors above",
    "latency": "Response time above",
    "cost": "Cost this month above",
    "vulnerabilities": "Critical vulnerabilities in the live release above",
}


def unit(metric: str, target: str) -> str:
    if metric == "down":
        return ""
    if metric in ("cpu", "memory"):
        return "% of the app's allowance"
    if metric == "errors_5xx":
        return "% of requests" if target == "site" else "responses"
    if metric == "cost":
        return "in the account's currency"
    if metric == "vulnerabilities":
        return ""
    return "seconds"


def describe(metric: str, threshold: float, minutes: int, target: str) -> str:
    if metric == "down":
        what = "no healthy targets" if target == "service" else "the container is not running"
        return f"App is down ({what}) for {minutes} min"
    if metric == "cost":
        return f"Cost this month above {threshold:g} (in the account's currency)"
    if metric == "vulnerabilities":
        return f"More than {threshold:g} critical vulnerabilities in the live release"
    return f"{LABELS[metric]} {threshold:g} {unit(metric, target)} for {minutes} min"


def breaching(metric: str, value: float, threshold: float) -> bool:
    if metric == "down":
        return value >= 1
    return value > threshold


@dataclass(frozen=True, slots=True)
class Decision:
    state: str  # "ok" | "firing"
    breach_since: datetime | None
    transition: str | None  # "firing" | "resolved" | None


def decide(
    *, metric: str, value: float | None, threshold: float, minutes: int, state: str,
    breach_since: datetime | None, now: datetime, aggregated: bool,
    slack: timedelta = timedelta(0),
) -> Decision:  # fmt: skip
    """``aggregated``: ``value`` already covers the whole duration (CloudWatch). Otherwise it is
    one sample and the breach must last ``minutes`` across checks (local Docker). ``slack``
    (half the check interval) keeps checks that run a moment early from waiting a whole extra
    interval."""
    if value is None:  # no data: change nothing
        return Decision(state, breach_since, None)
    if not breaching(metric, value, threshold):
        return Decision("ok", None, "resolved" if state == "firing" else None)
    since = breach_since or now
    if state == "firing":
        return Decision("firing", since, None)
    if aggregated or now - since + slack >= timedelta(minutes=minutes):
        return Decision("firing", since, "firing")
    return Decision("ok", since, None)
