"""Infrastructure workflow payloads (standard library only)."""

from __future__ import annotations

from dataclasses import dataclass

ACT_PLAN = "infra.plan"
ACT_APPLY = "infra.apply"
ACT_FAIL = "infra.mark_failed"
ACT_DRIFT = "infra.check_drift"
ACT_DRIFT_TARGETS = "infra.drift_targets"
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


@dataclass(frozen=True)
class StackRef:
    stack_id: str
    org_id: str
