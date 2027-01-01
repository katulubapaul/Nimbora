"""Alert workflows. Deterministic: all I/O happens in activities."""

from __future__ import annotations

import contextlib
from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError, WorkflowAlreadyStartedError
from temporalio.workflow import ParentClosePolicy

with workflow.unsafe.imports_passed_through():
    from nimbora.modules.alerts.workflow_types import (
        ACT_CHECK,
        ACT_DELIVER,
        ACT_TARGETS,
        ACT_TEST,
        ChannelRef,
        EnvironmentRef,
        EventRef,
        TestOutcome,
    )

_SHORT = timedelta(minutes=1)


@workflow.defn(name="CheckAllAlerts")
class CheckAllAlertsWorkflow:
    """Run by a Temporal schedule: evaluate every enabled rule, environment by environment."""

    @workflow.run
    async def run(self) -> int:
        targets: list[EnvironmentRef] = await workflow.execute_activity(
            ACT_TARGETS, result_type=list[EnvironmentRef], start_to_close_timeout=_SHORT,
            retry_policy=RetryPolicy(maximum_attempts=3),
        )  # fmt: skip
        fired = 0
        for ref in targets:
            try:
                events: list[str] = await workflow.execute_activity(
                    ACT_CHECK, ref, result_type=list[str], start_to_close_timeout=_SHORT,
                    retry_policy=RetryPolicy(maximum_attempts=2),
                )  # fmt: skip
            except ActivityError:
                workflow.logger.warning("alert check failed for %s", ref.environment_id)
                continue
            for event_id in events:
                fired += 1
                with contextlib.suppress(WorkflowAlreadyStartedError):
                    await workflow.start_child_workflow(
                        "DeliverAlert", EventRef(ref.org_id, event_id),
                        id=f"alert-deliver-{event_id}",
                        parent_close_policy=ParentClosePolicy.ABANDON,
                    )  # fmt: skip
        return fired


@workflow.defn(name="DeliverAlert")
class DeliverAlertWorkflow:
    """Notify every channel of one event. Channels that already succeeded are skipped."""

    @workflow.run
    async def run(self, ref: EventRef) -> None:
        await workflow.execute_activity(
            ACT_DELIVER, ref, start_to_close_timeout=timedelta(minutes=2),
            retry_policy=RetryPolicy(
                initial_interval=timedelta(seconds=30), backoff_coefficient=2,
                maximum_attempts=4,
            ),
        )  # fmt: skip


@workflow.defn(name="TestNotificationChannel")
class TestChannelWorkflow:
    @workflow.run
    async def run(self, ref: ChannelRef) -> TestOutcome:
        outcome: TestOutcome = await workflow.execute_activity(
            ACT_TEST, ref, result_type=TestOutcome, start_to_close_timeout=timedelta(seconds=25),
            retry_policy=RetryPolicy(maximum_attempts=1),
        )  # fmt: skip
        return outcome
