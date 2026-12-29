"""Readiness checks for backing services."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Mapping

from nimbora.core import redis_client
from nimbora.core.logging import get_logger
from nimbora.core.runtime import Runtime
from nimbora.modules.system.schemas import CheckResult, ReadinessResponse

Check = Callable[[], Awaitable[None]]

_log = get_logger("nimbora.readiness")


class ReadinessService:
    def __init__(self, checks: Mapping[str, Check], timeout_seconds: float) -> None:
        self._checks = dict(checks)
        self._timeout = timeout_seconds

    @classmethod
    def from_runtime(cls, runtime: Runtime) -> ReadinessService:
        redis = runtime.redis

        async def redis_check() -> None:
            await redis_client.ping(redis)

        checks: dict[str, Check] = {"database": runtime.db.ping, "redis": redis_check}
        if runtime.temporal.configured:
            checks["temporal"] = runtime.temporal.ping
        return cls(checks, timeout_seconds=runtime.settings.readiness_timeout_seconds)

    async def _run(self, name: str, check: Check) -> CheckResult:
        start = time.perf_counter()
        try:
            await asyncio.wait_for(check(), timeout=self._timeout)
            ok = True
        except Exception as exc:
            # Details go to logs only; HTTP clients never see them.
            _log.warning("readiness_check_failed", check=name, error_type=type(exc).__name__)
            ok = False
        latency = round((time.perf_counter() - start) * 1000, 2)
        return CheckResult(status="ok" if ok else "error", latency_ms=latency)

    async def check(self) -> ReadinessResponse:
        names = list(self._checks)
        results = await asyncio.gather(*(self._run(n, self._checks[n]) for n in names))
        checks = dict(zip(names, results, strict=True))
        healthy = all(r.status == "ok" for r in results)
        return ReadinessResponse(status="ok" if healthy else "degraded", checks=checks)
