"""Observation workflows. Deterministic: all I/O happens in activities."""

from __future__ import annotations

from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy

with workflow.unsafe.imports_passed_through():
    from nimbora.modules.observe.workflow_types import ACT_READ, ReadRequest


@workflow.defn(name="ReadObservations")
class ReadObservationsWorkflow:
    """Read logs or metrics once. The API waits for this; it must stay fast."""

    @workflow.run
    async def run(self, req: ReadRequest) -> str:
        result: str = await workflow.execute_activity(
            ACT_READ,
            req,
            result_type=str,
            start_to_close_timeout=timedelta(seconds=25),
            retry_policy=RetryPolicy(
                maximum_attempts=2, non_retryable_error_types=["UserFacingError"]
            ),
        )
        return result
