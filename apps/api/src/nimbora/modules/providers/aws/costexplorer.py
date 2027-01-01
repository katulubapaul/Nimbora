"""Worker only: daily costs by Nimbora's stack tag from AWS Cost Explorer.

Cost Explorer charges per request, so callers read rarely and store what they get.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

TAG = "nimbora-stack"
REGION = "us-east-1"  # Cost Explorer is a global service served from us-east-1
_MAX_PAGES = 20


class CostError(Exception):
    """Messages are safe to show."""


@dataclass(frozen=True, slots=True)
class DailyCost:
    day: date
    stack: str  # the tag's value (a stack ID), or "" for cost without the tag
    amount: float
    currency: str
    estimated: bool


def _code(exc: ClientError) -> str:
    return str(exc.response.get("Error", {}).get("Code", ""))


def _wrap(exc: Exception) -> CostError:
    if isinstance(exc, ClientError):
        code = _code(exc)
        if code in ("AccessDeniedException", "AccessDenied"):
            return CostError(
                "The AWS role may not read costs. Update the CloudFormation stack with the current "
                "template (5f-1 or later), then verify the connection again. In an AWS "
                "Organization, member accounts also need Cost Explorer access from the payer."
            )
        if code == "DataUnavailableException":
            return CostError(
                "Cost Explorer has no data for this account yet. It is enabled once per account "
                "in the billing console and takes up to 24 hours to prepare."
            )
        if code == "LimitExceededException":
            return CostError("Cost Explorer is rate limiting requests. Try again later.")
        return CostError(f"Cost Explorer refused the request ({code or 'error'}).")
    return CostError("Nimbora could not reach Cost Explorer. Try again later.")


def period(today: date) -> tuple[date, date]:
    """From the first day of the previous month to tomorrow (Cost Explorer's end is exclusive)."""
    first = today.replace(day=1)
    previous = (first - timedelta(days=1)).replace(day=1)
    return previous, today + timedelta(days=1)


def request(start: date, end: date) -> dict[str, Any]:
    return {
        "TimePeriod": {"Start": start.isoformat(), "End": end.isoformat()},
        "Granularity": "DAILY",
        "Metrics": ["UnblendedCost"],
        "GroupBy": [{"Type": "TAG", "Key": TAG}],
    }


def parse(pages: list[dict[str, Any]]) -> list[DailyCost]:
    out: list[DailyCost] = []
    for page in pages:
        for result in page.get("ResultsByTime") or []:
            day = date.fromisoformat(str(result["TimePeriod"]["Start"]))
            estimated = bool(result.get("Estimated"))
            for group in result.get("Groups") or []:
                key = str((group.get("Keys") or [""])[0])
                # Tag groups look like "nimbora-stack$<value>"; "nimbora-stack$" is untagged.
                value = key.split("$", 1)[1] if "$" in key else key
                metric = (group.get("Metrics") or {}).get("UnblendedCost") or {}
                amount = float(metric.get("Amount") or 0)
                if amount == 0:
                    continue
                out.append(
                    DailyCost(day, value.strip()[:40], amount, str(metric.get("Unit") or "USD")[:3],
                              estimated)
                )  # fmt: skip
            if not result.get("Groups"):  # no tag data at all: the total is all unattributed
                metric = (result.get("Total") or {}).get("UnblendedCost") or {}
                amount = float(metric.get("Amount") or 0)
                if amount:
                    out.append(
                        DailyCost(day, "", amount, str(metric.get("Unit") or "USD")[:3], estimated)
                    )
    return out


def read(ce: Any, today: date) -> list[DailyCost]:
    start, end = period(today)
    kwargs = request(start, end)
    pages: list[dict[str, Any]] = []
    try:
        for _ in range(_MAX_PAGES):
            page = ce.get_cost_and_usage(**kwargs)
            pages.append(page)
            token = page.get("NextPageToken")
            if not token:
                break
            kwargs["NextPageToken"] = token
    except (ClientError, BotoCoreError) as exc:
        raise _wrap(exc) from exc
    return parse(pages)


def tag_status(ce: Any) -> str:
    """ "active", "inactive" (costs are not reported by the tag), or "unknown"."""
    try:
        out = ce.list_cost_allocation_tags(TagKeys=[TAG])
    except (ClientError, BotoCoreError):
        return "unknown"  # not available to member accounts of an AWS Organization, for one
    for tag in out.get("CostAllocationTags") or []:
        if tag.get("TagKey") == TAG:
            return "active" if str(tag.get("Status")).lower() == "active" else "inactive"
    return "inactive"  # AWS has not seen the tag yet, or it was never activated
