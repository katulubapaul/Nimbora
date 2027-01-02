"""Temporal worker. Run with ``python -m nimbora.worker``.

Same codebase as the API (ADR-0001), different entry point. Activities run here; the API only
starts workflows.
"""

from __future__ import annotations

import asyncio
import contextlib
import signal
from datetime import timedelta

from temporalio.client import (
    Client,
    Schedule,
    ScheduleActionStartWorkflow,
    ScheduleAlreadyRunningError,
    ScheduleIntervalSpec,
    ScheduleOverlapPolicy,
    SchedulePolicy,
    ScheduleSpec,
    ScheduleUpdate,
)
from temporalio.service import RPCError
from temporalio.worker import Worker

from nimbora.core.config import Settings, get_settings
from nimbora.core.logging import configure_logging, get_logger
from nimbora.core.runtime import Runtime
from nimbora.modules.alerts.activities import AlertActivities
from nimbora.modules.alerts.workflows import (
    CheckAllAlertsWorkflow,
    DeliverAlertWorkflow,
    TestChannelWorkflow,
)
from nimbora.modules.assistant.activities import AssistantActivities
from nimbora.modules.assistant.workflows import AssistantTurnWorkflow, ExplainFailureWorkflow
from nimbora.modules.builds.activities import BuildActivities
from nimbora.modules.builds.workflows import BuildImageWorkflow
from nimbora.modules.costs.activities import CostActivities
from nimbora.modules.costs.workflows import RefreshAllCostsWorkflow, RefreshCostsWorkflow
from nimbora.modules.deployments.activities import DeploymentActivities
from nimbora.modules.deployments.workflows import DeployReleaseWorkflow, TeardownWorkflow
from nimbora.modules.detection.activities import DetectionActivities
from nimbora.modules.detection.workflows import DetectApplicationWorkflow
from nimbora.modules.domains.activities import DomainActivities
from nimbora.modules.domains.workflows import (
    AttachDomainsWorkflow,
    RequestCertificateWorkflow,
    RetireCertificateWorkflow,
)
from nimbora.modules.infra.activities import InfraActivities
from nimbora.modules.infra.workflows import (
    ApplyWorkflow,
    CheckAllDriftWorkflow,
    CheckStackDriftWorkflow,
    PlanWorkflow,
)
from nimbora.modules.observe.activities import ObserveActivities
from nimbora.modules.observe.workflows import ReadObservationsWorkflow
from nimbora.modules.providers.activities import ProviderActivities
from nimbora.modules.providers.workflows import VerifyConnectionWorkflow
from nimbora.modules.scans.activities import ScanActivities
from nimbora.modules.scans.workflows import RescanLiveImagesWorkflow, ScanImageWorkflow

WORKFLOWS = [
    DetectApplicationWorkflow,
    BuildImageWorkflow,
    DeployReleaseWorkflow,
    TeardownWorkflow,
    VerifyConnectionWorkflow,
    PlanWorkflow,
    ApplyWorkflow,
    CheckStackDriftWorkflow,
    CheckAllDriftWorkflow,
    RequestCertificateWorkflow,
    RetireCertificateWorkflow,
    AttachDomainsWorkflow,
    ReadObservationsWorkflow,
    CheckAllAlertsWorkflow,
    DeliverAlertWorkflow,
    TestChannelWorkflow,
    ScanImageWorkflow,
    RescanLiveImagesWorkflow,
    RefreshCostsWorkflow,
    RefreshAllCostsWorkflow,
    ExplainFailureWorkflow,
    AssistantTurnWorkflow,
]
DRIFT_SCHEDULE_ID = "nimbora-drift-checks"
ALERT_SCHEDULE_ID = "nimbora-alert-checks"
RESCAN_SCHEDULE_ID = "nimbora-image-rescans"
COST_SCHEDULE_ID = "nimbora-cost-refresh"


async def ensure_cost_schedule(client: Client, settings: Settings) -> None:
    """Read costs from Cost Explorer periodically (0 hours removes the schedule)."""
    handle = client.get_schedule_handle(COST_SCHEDULE_ID)
    if settings.cost_refresh_interval_hours <= 0:
        with contextlib.suppress(RPCError):
            await handle.delete()
        return
    schedule = Schedule(
        action=ScheduleActionStartWorkflow(
            "RefreshAllCosts", id="costs-all", task_queue=settings.temporal_task_queue
        ),
        spec=ScheduleSpec(
            intervals=[
                ScheduleIntervalSpec(every=timedelta(hours=settings.cost_refresh_interval_hours))
            ]
        ),
        policy=SchedulePolicy(overlap=ScheduleOverlapPolicy.SKIP),
    )
    try:
        await client.create_schedule(COST_SCHEDULE_ID, schedule)
    except ScheduleAlreadyRunningError:
        await handle.update(lambda _: ScheduleUpdate(schedule=schedule))


async def ensure_rescan_schedule(client: Client, settings: Settings) -> None:
    """Rescan live releases periodically (off when scanning is off or the interval is 0)."""
    handle = client.get_schedule_handle(RESCAN_SCHEDULE_ID)
    if settings.image_rescan_interval_hours <= 0 or not settings.trivy_path:
        with contextlib.suppress(RPCError):
            await handle.delete()
        return
    schedule = Schedule(
        action=ScheduleActionStartWorkflow(
            "RescanLiveImages", id="rescan-live", task_queue=settings.temporal_task_queue
        ),
        spec=ScheduleSpec(
            intervals=[
                ScheduleIntervalSpec(every=timedelta(hours=settings.image_rescan_interval_hours))
            ]
        ),
        policy=SchedulePolicy(overlap=ScheduleOverlapPolicy.SKIP),
    )
    try:
        await client.create_schedule(RESCAN_SCHEDULE_ID, schedule)
    except ScheduleAlreadyRunningError:
        await handle.update(lambda _: ScheduleUpdate(schedule=schedule))


async def ensure_alert_schedule(client: Client, settings: Settings) -> None:
    """Create or update the schedule that evaluates alert rules (0 minutes removes it)."""
    handle = client.get_schedule_handle(ALERT_SCHEDULE_ID)
    if settings.alert_check_interval_minutes <= 0:
        with contextlib.suppress(RPCError):
            await handle.delete()
        return
    schedule = Schedule(
        action=ScheduleActionStartWorkflow(
            "CheckAllAlerts", id="alerts-all", task_queue=settings.temporal_task_queue
        ),
        spec=ScheduleSpec(
            intervals=[
                ScheduleIntervalSpec(every=timedelta(minutes=settings.alert_check_interval_minutes))
            ]
        ),
        policy=SchedulePolicy(overlap=ScheduleOverlapPolicy.SKIP),
    )
    try:
        await client.create_schedule(ALERT_SCHEDULE_ID, schedule)
    except ScheduleAlreadyRunningError:
        await handle.update(lambda _: ScheduleUpdate(schedule=schedule))


async def ensure_drift_schedule(client: Client, settings: Settings) -> None:
    """Create or update the schedule that checks all stacks for drift (0 hours removes it)."""
    handle = client.get_schedule_handle(DRIFT_SCHEDULE_ID)
    if settings.drift_check_interval_hours <= 0:
        with contextlib.suppress(RPCError):
            await handle.delete()
        return
    schedule = Schedule(
        action=ScheduleActionStartWorkflow(
            "CheckAllDrift", id="drift-all", task_queue=settings.temporal_task_queue
        ),
        spec=ScheduleSpec(
            intervals=[
                ScheduleIntervalSpec(every=timedelta(hours=settings.drift_check_interval_hours))
            ]
        ),
        policy=SchedulePolicy(overlap=ScheduleOverlapPolicy.SKIP),
    )
    try:
        await client.create_schedule(DRIFT_SCHEDULE_ID, schedule)
    except ScheduleAlreadyRunningError:
        await handle.update(lambda _: ScheduleUpdate(schedule=schedule))


def build_worker(client: Client, runtime: Runtime) -> Worker:
    activities = [
        *DetectionActivities(runtime).all(),
        *BuildActivities(runtime).all(),
        *DeploymentActivities(runtime).all(),
        *ProviderActivities(runtime).all(),
        *InfraActivities(runtime).all(),
        *DomainActivities(runtime).all(),
        *ObserveActivities(runtime).all(),
        *AlertActivities(runtime).all(),
        *ScanActivities(runtime).all(),
        *CostActivities(runtime).all(),
        *AssistantActivities(runtime).all(),
    ]
    return Worker(
        client,
        task_queue=runtime.settings.temporal_task_queue,
        workflows=WORKFLOWS,
        activities=activities,  # type: ignore[arg-type]
        max_concurrent_activities=8,
    )


async def main() -> None:
    settings = get_settings()
    configure_logging(settings)
    log = get_logger("nimbora.worker")
    if not settings.temporal_address:
        raise SystemExit("NIMBORA_TEMPORAL_ADDRESS is required to run the worker.")
    runtime = Runtime.create(settings)
    client = await Client.connect(settings.temporal_address, namespace=settings.temporal_namespace)
    worker = build_worker(client, runtime)
    await ensure_drift_schedule(client, settings)
    await ensure_alert_schedule(client, settings)
    await ensure_rescan_schedule(client, settings)
    await ensure_cost_schedule(client, settings)

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)

    log.info("worker_started", task_queue=settings.temporal_task_queue)
    async with worker:
        await stop.wait()
    await runtime.close()
    log.info("worker_stopped")


if __name__ == "__main__":
    asyncio.run(main())
