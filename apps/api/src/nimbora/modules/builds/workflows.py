"""BuildImage workflow. Deterministic: all I/O happens in activities."""

from __future__ import annotations

import asyncio
import contextlib
from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import (
    ActivityError,
    ApplicationError,
    CancelledError,
    WorkflowAlreadyStartedError,
)
from temporalio.workflow import ActivityCancellationType, ParentClosePolicy

with workflow.unsafe.imports_passed_through():
    from nimbora.modules.builds.workflow_types import (
        ACTIVITY_CANCELED,
        ACTIVITY_FAIL,
        ACTIVITY_PREPARE,
        ACTIVITY_RUN,
        SCAN_WORKFLOW,
        USER_FACING_ERROR,
        BuildFailure,
        BuildInput,
        ScanRequest,
    )

_GENERIC = "The build failed unexpectedly. Try again; if it keeps failing, check the worker logs."


@workflow.defn(name="BuildImage")
class BuildImageWorkflow:
    @workflow.run
    async def run(self, inp: BuildInput) -> str:
        try:
            await workflow.execute_activity(
                ACTIVITY_PREPARE,
                inp,
                start_to_close_timeout=timedelta(minutes=10),
                retry_policy=RetryPolicy(
                    maximum_attempts=3, non_retryable_error_types=[USER_FACING_ERROR]
                ),
            )
            await workflow.execute_activity(
                ACTIVITY_RUN,
                inp,
                start_to_close_timeout=timedelta(seconds=inp.timeout_seconds + 300),
                heartbeat_timeout=timedelta(seconds=30),
                retry_policy=RetryPolicy(maximum_attempts=1),
                # Report "canceled" only after buildctl has actually been stopped.
                cancellation_type=ActivityCancellationType.WAIT_CANCELLATION_COMPLETED,
            )
        except (asyncio.CancelledError, CancelledError):
            await self._finish(
                ACTIVITY_CANCELED, BuildFailure(inp.build_id, inp.org_id, "Canceled.")
            )
            return "canceled"
        except ActivityError as err:
            if isinstance(err.cause, CancelledError):
                await self._finish(
                    ACTIVITY_CANCELED, BuildFailure(inp.build_id, inp.org_id, "Canceled.")
                )
                return "canceled"
            cause = err.cause
            message = (
                cause.message
                if isinstance(cause, ApplicationError) and cause.type == USER_FACING_ERROR
                else _GENERIC
            )
            await self._finish(ACTIVITY_FAIL, BuildFailure(inp.build_id, inp.org_id, message))
            return "failed"
        if workflow.patched("scan-after-build"):
            # Scan the image separately (Phase 5e); the build is done either way.
            with contextlib.suppress(WorkflowAlreadyStartedError):
                await workflow.start_child_workflow(
                    SCAN_WORKFLOW, ScanRequest(inp.build_id, inp.org_id),
                    id=f"scan-{inp.build_id}", parent_close_policy=ParentClosePolicy.ABANDON,
                )  # fmt: skip
        return "succeeded"

    async def _finish(self, activity_name: str, payload: BuildFailure) -> None:
        # Runs even after cancellation: recording the outcome must not be cancelled itself.
        await asyncio.shield(
            asyncio.ensure_future(
                workflow.execute_activity(
                    activity_name,
                    payload,
                    start_to_close_timeout=timedelta(seconds=30),
                    retry_policy=RetryPolicy(maximum_attempts=5),
                )
            )
        )
