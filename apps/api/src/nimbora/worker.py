"""Temporal worker. Run with ``python -m nimbora.worker``.

Same codebase as the API (ADR-0001), different entry point. Activities run here; the API only
starts workflows.
"""

from __future__ import annotations

import asyncio
import signal

from temporalio.client import Client
from temporalio.worker import Worker

from nimbora.core.config import get_settings
from nimbora.core.logging import configure_logging, get_logger
from nimbora.core.runtime import Runtime
from nimbora.modules.builds.activities import BuildActivities
from nimbora.modules.builds.workflows import BuildImageWorkflow
from nimbora.modules.deployments.activities import DeploymentActivities
from nimbora.modules.deployments.workflows import DeployReleaseWorkflow, TeardownWorkflow
from nimbora.modules.detection.activities import DetectionActivities
from nimbora.modules.detection.workflows import DetectApplicationWorkflow
from nimbora.modules.infra.activities import InfraActivities
from nimbora.modules.infra.workflows import ApplyWorkflow, PlanWorkflow
from nimbora.modules.providers.activities import ProviderActivities
from nimbora.modules.providers.workflows import VerifyConnectionWorkflow

WORKFLOWS = [
    DetectApplicationWorkflow,
    BuildImageWorkflow,
    DeployReleaseWorkflow,
    TeardownWorkflow,
    VerifyConnectionWorkflow,
    PlanWorkflow,
    ApplyWorkflow,
]


def build_worker(client: Client, runtime: Runtime) -> Worker:
    activities = [
        *DetectionActivities(runtime).all(),
        *BuildActivities(runtime).all(),
        *DeploymentActivities(runtime).all(),
        *ProviderActivities(runtime).all(),
        *InfraActivities(runtime).all(),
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
