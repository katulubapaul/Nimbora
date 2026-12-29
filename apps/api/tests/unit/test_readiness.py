from __future__ import annotations

import asyncio

from nimbora.modules.system.service import ReadinessService


async def ok() -> None:
    return None


async def fail() -> None:
    raise ConnectionError("connection to 10.0.0.5 refused (password=hunter2)")


async def hang() -> None:
    await asyncio.sleep(10)


async def test_all_checks_pass() -> None:
    result = await ReadinessService({"a": ok, "b": ok}, timeout_seconds=1).check()
    assert result.status == "ok"
    assert {name: r.status for name, r in result.checks.items()} == {"a": "ok", "b": "ok"}
    assert all(r.latency_ms >= 0 for r in result.checks.values())


async def test_failure_marks_degraded_without_leaking_details() -> None:
    result = await ReadinessService({"db": ok, "redis": fail}, timeout_seconds=1).check()
    assert result.status == "degraded"
    assert result.checks["db"].status == "ok"
    assert result.checks["redis"].status == "error"
    dumped = result.model_dump_json()
    assert "10.0.0.5" not in dumped
    assert "hunter2" not in dumped


async def test_timeout_counts_as_error_and_checks_run_concurrently() -> None:
    loop = asyncio.get_running_loop()
    start = loop.time()
    result = await ReadinessService({"slow1": hang, "slow2": hang}, timeout_seconds=0.2).check()
    elapsed = loop.time() - start
    assert result.status == "degraded"
    assert all(r.status == "error" for r in result.checks.values())
    assert elapsed < 0.35, "checks should run concurrently, not sequentially"
