"""Temporal client access. The API only starts and queries workflows; the worker runs them."""

from __future__ import annotations

import asyncio
from datetime import timedelta

from temporalio.client import Client

from nimbora.core.config import Settings
from nimbora.core.errors import ServiceUnavailableError
from nimbora.core.logging import get_logger

_log = get_logger("nimbora.temporal")
_CONNECT_TIMEOUT_SECONDS = 5


class TemporalConnection:
    """Lazily connects once per process; reconnects after a failure."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client: Client | None = None
        self._lock = asyncio.Lock()

    @property
    def configured(self) -> bool:
        return self._settings.temporal_address is not None

    async def client(self) -> Client:
        if not self.configured:
            raise ServiceUnavailableError(
                "Background workflows are not configured on this instance "
                "(NIMBORA_TEMPORAL_ADDRESS)."
            )
        async with self._lock:
            if self._client is None:
                try:
                    self._client = await asyncio.wait_for(
                        Client.connect(
                            self._settings.temporal_address or "",
                            namespace=self._settings.temporal_namespace,
                        ),
                        timeout=_CONNECT_TIMEOUT_SECONDS,
                    )
                except Exception as exc:
                    _log.warning("temporal_unavailable", error_type=type(exc).__name__)
                    raise ServiceUnavailableError(
                        "The workflow service is unavailable. Try again shortly."
                    ) from exc
            return self._client

    async def ping(self) -> None:
        client = await self.client()
        await client.service_client.check_health(timeout=timedelta(seconds=2))

    @property
    def task_queue(self) -> str:
        return self._settings.temporal_task_queue
