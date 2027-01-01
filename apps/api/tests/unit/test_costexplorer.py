"""Parsing Cost Explorer results grouped by Nimbora's stack tag."""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest
from botocore.exceptions import ClientError

from nimbora.modules.alerts.rules import SUPPORTED, describe
from nimbora.modules.providers.aws import costexplorer


def day(d: str, groups: list[tuple[str, str]], estimated: bool = False) -> dict[str, Any]:
    return {
        "TimePeriod": {"Start": d, "End": d},
        "Estimated": estimated,
        "Groups": [
            {"Keys": [k], "Metrics": {"UnblendedCost": {"Amount": a, "Unit": "USD"}}}
            for k, a in groups
        ],
    }


def test_period_covers_the_previous_and_current_month() -> None:
    assert costexplorer.period(date(2027, 3, 15)) == (date(2027, 2, 1), date(2027, 3, 16))
    assert costexplorer.period(date(2027, 1, 1)) == (date(2026, 12, 1), date(2027, 1, 2))
    req = costexplorer.request(date(2027, 2, 1), date(2027, 3, 16))
    assert req["GroupBy"] == [{"Type": "TAG", "Key": "nimbora-stack"}]
    assert req["Metrics"] == ["UnblendedCost"]


def test_parse_groups_untagged_and_zero() -> None:
    pages = [
        {"ResultsByTime": [day("2027-03-01", [("nimbora-stack$abc", "1.25"), ("nimbora-stack$", "3.5"),
                                              ("nimbora-stack$def", "0")], estimated=True)]},
        {"ResultsByTime": [{"TimePeriod": {"Start": "2027-03-02"}, "Groups": [],
                            "Total": {"UnblendedCost": {"Amount": "2", "Unit": "USD"}}}]},
    ]  # fmt: skip
    got = costexplorer.parse(pages)
    assert [(c.day.isoformat(), c.stack, c.amount, c.estimated) for c in got] == [
        ("2027-03-01", "abc", 1.25, True), ("2027-03-01", "", 3.5, True),
        ("2027-03-02", "", 2.0, False),
    ]  # fmt: skip


class FakeCe:
    def __init__(self, pages: list[dict[str, Any]], tags: Any = None) -> None:
        self.pages, self.calls, self.tags = pages, [], tags

    def get_cost_and_usage(self, **kw: Any) -> dict[str, Any]:
        self.calls.append(kw)
        return self.pages[len(self.calls) - 1]

    def list_cost_allocation_tags(self, **kw: Any) -> dict[str, Any]:
        if isinstance(self.tags, Exception):
            raise self.tags
        return {"CostAllocationTags": self.tags or []}


def test_read_follows_pages_and_reports_tag_status() -> None:
    ce = FakeCe([{"ResultsByTime": [day("2027-03-01", [("nimbora-stack$a", "1")])],
                  "NextPageToken": "t"},
                 {"ResultsByTime": [day("2027-03-02", [("nimbora-stack$a", "2")])]}])  # fmt: skip
    got = costexplorer.read(ce, date(2027, 3, 2))
    assert [c.amount for c in got] == [1.0, 2.0]
    assert ce.calls[1]["NextPageToken"] == "t"
    assert (
        costexplorer.tag_status(FakeCe([], [{"TagKey": "nimbora-stack", "Status": "Active"}]))
        == "active"
    )
    assert (
        costexplorer.tag_status(FakeCe([], [{"TagKey": "nimbora-stack", "Status": "Inactive"}]))
        == "inactive"
    )
    assert costexplorer.tag_status(FakeCe([], [])) == "inactive"
    denied = ClientError({"Error": {"Code": "AccessDeniedException"}}, "ListCostAllocationTags")
    assert costexplorer.tag_status(FakeCe([], denied)) == "unknown"


def test_errors_explain_what_to_do() -> None:
    class Denied:
        def get_cost_and_usage(self, **kw: Any) -> Any:
            raise ClientError({"Error": {"Code": "AccessDeniedException"}}, "GetCostAndUsage")

    with pytest.raises(costexplorer.CostError, match="5f-1"):
        costexplorer.read(Denied(), date(2027, 3, 2))


def test_cost_and_vulnerability_rules() -> None:
    assert "cost" in SUPPORTED["service"] and "cost" in SUPPORTED["site"]  # noqa: PT018
    assert "cost" not in SUPPORTED["local"]
    assert all("vulnerabilities" in m for m in SUPPORTED.values())
    assert (
        describe("cost", 50, 1, "service") == "Cost this month above 50 (in the account's currency)"
    )
    assert (
        describe("vulnerabilities", 0, 1, "local")
        == "More than 0 critical vulnerabilities in the live release"
    )
