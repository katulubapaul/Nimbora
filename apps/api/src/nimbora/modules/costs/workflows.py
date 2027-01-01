"""Cost workflows. Deterministic: all I/O happens in activities."""

from __future__ import annotations

from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError

with workflow.unsafe.imports_passed_through():
    from nimbora.modules.costs.workflow_types import ACT_CONNECTIONS, ACT_REFRESH, ConnectionRef

_REFRESH_RETRY = RetryPolicy(
    initial_interval=timedelta(seconds=30), maximum_attempts=3,
    non_retryable_error_types=["UserFacingError"],
)  # fmt: skip


@workflow.defn(name="RefreshCosts")
class RefreshCostsWorkflow:
    @workflow.run
    async def run(self, ref: ConnectionRef) -> str:
        status: str = await workflow.execute_activity(
            ACT_REFRESH, ref, result_type=str, start_to_close_timeout=timedelta(minutes=5),
            retry_policy=_REFRESH_RETRY,
        )  # fmt: skip
        return status


@workflow.defn(name="RefreshAllCosts")
class RefreshAllCostsWorkflow:
    """Run by a Temporal schedule: every connection with stacks, one after another."""

    @workflow.run
    async def run(self) -> int:
        refs: list[ConnectionRef] = await workflow.execute_activity(
            ACT_CONNECTIONS, result_type=list[ConnectionRef],
            start_to_close_timeout=timedelta(minutes=5),
            retry_policy=RetryPolicy(maximum_attempts=3),
        )  # fmt: skip
        done = 0
        for ref in refs:
            try:
                await workflow.execute_activity(
                    ACT_REFRESH, ref, result_type=str, start_to_close_timeout=timedelta(minutes=5),
                    retry_policy=_REFRESH_RETRY,
                )  # fmt: skip
                done += 1
            except ActivityError:
                workflow.logger.warning("cost refresh failed for %s", ref.connection_id)
        return done
