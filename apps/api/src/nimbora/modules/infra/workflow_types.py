"""Infrastructure workflow payloads (standard library only)."""

from __future__ import annotations

from dataclasses import dataclass

ACT_PLAN = "infra.plan"
ACT_APPLY = "infra.apply"
ACT_FAIL = "infra.mark_failed"
USER_FACING_ERROR = "UserFacingError"


@dataclass(frozen=True)
class PlanRef:
    plan_id: str
    org_id: str


@dataclass(frozen=True)
class PlanFailure:
    plan_id: str
    org_id: str
    message: str
