"""Infrastructure workflows. Deterministic: all I/O happens in activities."""

from __future__ import annotations

from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError, ApplicationError

with workflow.unsafe.imports_passed_through():
    from nimbora.modules.infra.workflow_types import (
        ACT_APPLY,
        ACT_FAIL,
        ACT_PLAN,
        USER_FACING_ERROR,
        PlanFailure,
        PlanRef,
    )

_GENERIC = "OpenTofu failed unexpectedly. See the output for details."
# OpenTofu runs are not idempotent mid-way (a half-applied run must be looked at, not replayed):
# activities retry only when they failed before starting OpenTofu.
_ONCE = RetryPolicy(maximum_attempts=1)


def _message(err: ActivityError) -> str:
    cause = err.cause
    if isinstance(cause, ApplicationError) and cause.type == USER_FACING_ERROR:
        return cause.message
    return _GENERIC


async def _run(activity_name: str, ref: PlanRef) -> str:
    try:
        result: str = await workflow.execute_activity(
            activity_name,
            ref,
            result_type=str,
            start_to_close_timeout=timedelta(hours=2),
            heartbeat_timeout=timedelta(minutes=2),
            retry_policy=_ONCE,
        )
        return result
    except ActivityError as err:
        await workflow.execute_activity(
            ACT_FAIL,
            PlanFailure(ref.plan_id, ref.org_id, _message(err)),
            start_to_close_timeout=timedelta(seconds=60),
            retry_policy=RetryPolicy(maximum_attempts=5),
        )
        return "failed"


@workflow.defn(name="PlanInfrastructure")
class PlanWorkflow:
    @workflow.run
    async def run(self, ref: PlanRef) -> str:
        return await _run(ACT_PLAN, ref)


@workflow.defn(name="ApplyInfrastructure")
class ApplyWorkflow:
    @workflow.run
    async def run(self, ref: PlanRef) -> str:
        return await _run(ACT_APPLY, ref)
