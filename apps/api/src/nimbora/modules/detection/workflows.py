"""Temporal workflow for application detection. Deterministic: all I/O happens in activities."""

from __future__ import annotations

from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError, ApplicationError

with workflow.unsafe.imports_passed_through():
    from nimbora.modules.detection.workflow_types import (
        ACTIVITY_ANALYZE,
        ACTIVITY_FAIL,
        ACTIVITY_PREPARE,
        USER_FACING_ERROR,
        DetectionFailure,
        DetectionInput,
    )

_GENERIC_FAILURE = (
    "Detection failed unexpectedly. Try again; if it keeps failing, check the worker logs."
)


@workflow.defn(name="DetectApplication")
class DetectApplicationWorkflow:
    @workflow.run
    async def run(self, inp: DetectionInput) -> str:
        try:
            await workflow.execute_activity(
                ACTIVITY_PREPARE,
                inp,
                start_to_close_timeout=timedelta(minutes=10),
                retry_policy=RetryPolicy(
                    maximum_attempts=3,
                    initial_interval=timedelta(seconds=2),
                    non_retryable_error_types=[USER_FACING_ERROR],
                ),
            )
            await workflow.execute_activity(
                ACTIVITY_ANALYZE,
                inp,
                start_to_close_timeout=timedelta(minutes=5),
                retry_policy=RetryPolicy(
                    maximum_attempts=2, non_retryable_error_types=[USER_FACING_ERROR]
                ),
            )
        except ActivityError as err:
            cause = err.cause
            message = (
                cause.message
                if isinstance(cause, ApplicationError) and cause.type == USER_FACING_ERROR
                else _GENERIC_FAILURE
            )
            await workflow.execute_activity(
                ACTIVITY_FAIL,
                DetectionFailure(inp.detection_id, inp.org_id, message),
                start_to_close_timeout=timedelta(seconds=30),
                retry_policy=RetryPolicy(maximum_attempts=5),
            )
            return "failed"
        return "succeeded"
