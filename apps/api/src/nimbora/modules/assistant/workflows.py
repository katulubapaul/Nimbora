"""Assistant workflows. Deterministic: all I/O happens in activities."""

from __future__ import annotations

from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy

with workflow.unsafe.imports_passed_through():
    from nimbora.modules.assistant.workflow_types import ACT_EXPLAIN, ExplainRef


@workflow.defn(name="ExplainFailure")
class ExplainFailureWorkflow:
    @workflow.run
    async def run(self, ref: ExplainRef) -> str:
        status: str = await workflow.execute_activity(
            ACT_EXPLAIN, ref, result_type=str, start_to_close_timeout=timedelta(minutes=6),
            retry_policy=RetryPolicy(maximum_attempts=1),  # a model call costs money: no retries
        )  # fmt: skip
        return status
