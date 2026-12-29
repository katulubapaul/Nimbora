"""Cloud connection workflows. Deterministic: all I/O happens in activities."""

from __future__ import annotations

from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError

with workflow.unsafe.imports_passed_through():
    from nimbora.modules.providers.workflow_types import (
        ACT_FAIL,
        ACT_VERIFY,
        VerifyFailure,
        VerifyInput,
    )

_GENERIC = "Nimbora could not reach AWS to verify the connection. Try again in a few minutes."


@workflow.defn(name="VerifyCloudConnection")
class VerifyConnectionWorkflow:
    @workflow.run
    async def run(self, inp: VerifyInput) -> str:
        try:
            # The activity records definite results (verified or a clear failure) itself and
            # raises only for transient trouble, which is retried.
            result: str = await workflow.execute_activity(
                ACT_VERIFY,
                inp,
                result_type=str,
                start_to_close_timeout=timedelta(minutes=2),
                retry_policy=RetryPolicy(maximum_attempts=4, initial_interval=timedelta(seconds=5)),
            )
            return result
        except ActivityError:
            await workflow.execute_activity(
                ACT_FAIL,
                VerifyFailure(inp.connection_id, inp.org_id, inp.role_arn, _GENERIC),
                start_to_close_timeout=timedelta(seconds=60),
                retry_policy=RetryPolicy(maximum_attempts=5),
            )
            return "failed"
