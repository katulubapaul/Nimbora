"""Deployment workflows. Deterministic: all I/O happens in activities."""

from __future__ import annotations

from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError, ApplicationError

with workflow.unsafe.imports_passed_through():
    from nimbora.modules.deployments.workflow_types import (
        ACT_FAIL,
        ACT_FINISH,
        ACT_PREPARE,
        ACT_PRUNE,
        ACT_REMOVE,
        ACT_ROUTE,
        ACT_START,
        ACT_TEARDOWN,
        USER_FACING_ERROR,
        ContainerRef,
        DeployInput,
        Failure,
        Started,
        TeardownInput,
    )

_GENERIC = "The deployment failed unexpectedly. The previous release keeps serving."
_SHORT = timedelta(seconds=60)
_RETRY = RetryPolicy(maximum_attempts=3, non_retryable_error_types=[USER_FACING_ERROR])


def _message(err: ActivityError) -> str:
    cause = err.cause
    if isinstance(cause, ApplicationError) and cause.type == USER_FACING_ERROR:
        return cause.message
    return _GENERIC


@workflow.defn(name="DeployRelease")
class DeployReleaseWorkflow:
    @workflow.run
    async def run(self, inp: DeployInput) -> str:
        started: Started | None = None
        try:
            await workflow.execute_activity(
                ACT_PREPARE, inp, start_to_close_timeout=_SHORT, retry_policy=_RETRY
            )
            started = await workflow.execute_activity(
                ACT_START,
                inp,
                result_type=Started,
                start_to_close_timeout=timedelta(minutes=15),
                heartbeat_timeout=timedelta(seconds=60),
                retry_policy=RetryPolicy(maximum_attempts=1),
            )
            ref = ContainerRef(inp.deployment_id, inp.org_id, started.container)
            await workflow.execute_activity(
                ACT_ROUTE, ref, start_to_close_timeout=_SHORT, retry_policy=_RETRY
            )
        except ActivityError as err:
            # Traffic was never switched: the previous release keeps serving.
            if started is not None:
                await workflow.execute_activity(
                    ACT_REMOVE,
                    ContainerRef(inp.deployment_id, inp.org_id, started.container),
                    start_to_close_timeout=_SHORT,
                    retry_policy=RetryPolicy(maximum_attempts=5),
                )
            await workflow.execute_activity(
                ACT_FAIL,
                Failure(inp.deployment_id, inp.org_id, _message(err)),
                start_to_close_timeout=_SHORT,
                retry_policy=RetryPolicy(maximum_attempts=5),
            )
            return "failed"

        # Traffic is on the new release from here; record it before cleaning up old containers.
        await workflow.execute_activity(
            ACT_FINISH,
            ref,
            start_to_close_timeout=_SHORT,
            retry_policy=RetryPolicy(maximum_attempts=10),
        )
        await workflow.execute_activity(
            ACT_PRUNE,
            ref,
            start_to_close_timeout=_SHORT,
            retry_policy=RetryPolicy(maximum_attempts=10),
        )
        return "succeeded"


@workflow.defn(name="TeardownEnvironments")
class TeardownWorkflow:
    @workflow.run
    async def run(self, inp: TeardownInput) -> int:
        await workflow.execute_activity(
            ACT_TEARDOWN,
            inp,
            start_to_close_timeout=timedelta(minutes=5),
            retry_policy=RetryPolicy(maximum_attempts=20, maximum_interval=timedelta(minutes=2)),
        )
        return len(inp.environment_ids)
