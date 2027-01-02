"""Assistant workflows. Deterministic: all I/O happens in activities."""

from __future__ import annotations

from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy

with workflow.unsafe.imports_passed_through():
    from nimbora.modules.assistant.workflow_types import (
        ACT_ANSWER,
        ACT_EXPLAIN,
        ExplainRef,
        TurnRef,
    )


@workflow.defn(name="ExplainFailure")
class ExplainFailureWorkflow:
    @workflow.run
    async def run(self, ref: ExplainRef) -> str:
        status: str = await workflow.execute_activity(
            ACT_EXPLAIN, ref, result_type=str, start_to_close_timeout=timedelta(minutes=6),
            retry_policy=RetryPolicy(maximum_attempts=1),  # a model call costs money: no retries
        )  # fmt: skip
        return status


@workflow.defn(name="AssistantTurn")
class AssistantTurnWorkflow:
    """One question: the activity runs the model and its tool calls (which only read or
    propose) and stores the answer. Tool results stay on the worker, out of this history."""

    @workflow.run
    async def run(self, ref: TurnRef) -> str:
        status: str = await workflow.execute_activity(
            ACT_ANSWER, ref, result_type=str, start_to_close_timeout=timedelta(minutes=12),
            retry_policy=RetryPolicy(maximum_attempts=1),  # model calls cost money; proposals
        )  # fmt: skip
        return status
