"""Scan workflows. Deterministic: all I/O happens in activities."""

from __future__ import annotations

import contextlib
from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import WorkflowAlreadyStartedError
from temporalio.workflow import ParentClosePolicy

with workflow.unsafe.imports_passed_through():
    from nimbora.modules.scans.workflow_types import ACT_LIVE, ACT_SCAN, ScanRequest


@workflow.defn(name="ScanImage")
class ScanImageWorkflow:
    @workflow.run
    async def run(self, req: ScanRequest) -> str:
        status: str = await workflow.execute_activity(
            ACT_SCAN, req, result_type=str, start_to_close_timeout=timedelta(hours=1),
            heartbeat_timeout=timedelta(minutes=2),
            retry_policy=RetryPolicy(
                initial_interval=timedelta(seconds=30), maximum_attempts=3,
                non_retryable_error_types=["UserFacingError"],
            ),
        )  # fmt: skip
        return status


@workflow.defn(name="RescanLiveImages")
class RescanLiveImagesWorkflow:
    """Run by a Temporal schedule: scan every live release again with a fresh database."""

    @workflow.run
    async def run(self) -> int:
        refs: list[ScanRequest] = await workflow.execute_activity(
            ACT_LIVE, result_type=list[ScanRequest], start_to_close_timeout=timedelta(minutes=5),
            retry_policy=RetryPolicy(maximum_attempts=3),
        )  # fmt: skip
        day = workflow.now().strftime("%Y%m%d%H")
        for ref in refs:
            with contextlib.suppress(WorkflowAlreadyStartedError):
                await workflow.start_child_workflow(
                    "ScanImage", ref, id=f"scan-{ref.build_id}-{day}",
                    parent_close_policy=ParentClosePolicy.ABANDON,
                )  # fmt: skip
        return len(refs)
