"""The buildctl runner, driven against the stand-in CLI (real BuildKit runs in CI)."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest

from nimbora.core.config import Settings
from nimbora.modules.builds.buildkit import (
    TRUNCATION_NOTICE,
    BuildFailedError,
    build_argv,
    run_build,
)

FAKE = str(Path(__file__).resolve().parents[1] / "helpers" / "fake_buildctl.py")


def settings(tmp_path: Path, **kw: object) -> Settings:
    values: dict[str, object] = {
        "buildkit_addr": f"unix://{tmp_path}/buildkitd.sock",
        "buildctl_path": FAKE,
        "registry": "registry:5000",
        "registry_insecure": True,
        "registry_username": "nimbora",
        "registry_password": "s3cret-registry-pass",
    }
    values.update(kw)
    return Settings(_env_file=None, **values)  # type: ignore[arg-type]


def dirs(tmp_path: Path, *markers: str) -> tuple[Path, Path]:
    ctx = tmp_path / "ctx"
    df = tmp_path / "df"
    ctx.mkdir()
    df.mkdir()
    (ctx / "app.js").write_text("console.log(1)")
    for m in markers:
        (ctx / m).write_text("")
    (df / "Dockerfile").write_text('FROM node:22-bookworm-slim\nCMD ["node", "app.js"]\n')
    return ctx, df


def records(tmp_path: Path) -> list[dict[str, object]]:
    return [json.loads(p.read_text()) for p in sorted(tmp_path.glob("buildctl-*.json"))]


async def run(
    tmp_path: Path, s: Settings, *markers: str, beats: list[int] | None = None
) -> tuple[object, Path]:
    ctx, df = dirs(tmp_path, *markers)
    log = tmp_path / "build.log"
    result = await run_build(
        s, context_dir=ctx, dockerfile_dir=df, dockerfile_name="Dockerfile",
        image="registry:5000/nimbora/o/p:b", log_path=log,
        heartbeat=lambda: beats.append(1) if beats is not None else None,
    )  # fmt: skip
    return result, log


def test_argv_is_fixed_and_contains_no_secrets(tmp_path: Path) -> None:
    s = settings(tmp_path)
    argv = build_argv(
        s, context_dir=Path("/c"), dockerfile_dir=Path("/d"), dockerfile_name="Dockerfile",
        image="registry:5000/nimbora/o/p:b", metadata_file=Path("/m.json"),
    )  # fmt: skip
    assert argv[:4] == [FAKE, "--addr", s.buildkit_addr, "build"]
    assert "type=image,name=registry:5000/nimbora/o/p:b,push=true,registry.insecure=true" in argv
    assert not any("s3cret" in a for a in argv)


async def test_successful_build_reports_digest_and_uses_private_credentials(tmp_path: Path) -> None:
    beats: list[int] = []
    result, log = await run(tmp_path, settings(tmp_path), beats=beats)
    assert result.digest.startswith("sha256:")  # type: ignore[attr-defined]
    assert beats
    text = log.read_text()
    assert "Pushed registry:5000/nimbora/o/p:b@sha256:" in text
    (rec,) = records(tmp_path)
    assert rec["config_mode"] == "0o600"
    assert "registry:5000" in rec["config"]["auths"]  # type: ignore[index]
    # Only a minimal environment reaches buildctl: no database URLs, keys, or tokens.
    assert set(rec["env_keys"]) <= {"PATH", "HOME", "DOCKER_CONFIG", "LC_CTYPE"}  # type: ignore[arg-type]
    assert "s3cret-registry-pass" not in text


async def test_failed_build_is_a_safe_error_with_log(tmp_path: Path) -> None:
    with pytest.raises(BuildFailedError, match="See the build log"):
        await run(tmp_path, settings(tmp_path), "NIMBORA_TEST_FAIL")
    assert "did not complete successfully" in (tmp_path / "build.log").read_text()


async def test_timeout_kills_the_build(tmp_path: Path) -> None:
    s = settings(tmp_path, build_timeout_seconds=60)
    object.__setattr__(s, "build_timeout_seconds", 1)  # below the setting's minimum, for speed
    with pytest.raises(BuildFailedError, match="timed out"):
        await run(tmp_path, s, "NIMBORA_TEST_SLOW")
    assert "Build timed out." in (tmp_path / "build.log").read_text()


async def test_cancellation_kills_the_build(tmp_path: Path) -> None:
    task = asyncio.create_task(run(tmp_path, settings(tmp_path), "NIMBORA_TEST_SLOW"))
    await asyncio.sleep(0.8)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert "Build canceled." in (tmp_path / "build.log").read_text()


async def test_logs_are_capped(tmp_path: Path) -> None:
    s = settings(tmp_path, build_log_max_bytes=64 * 1024)
    _, log = await run(tmp_path, s, "NIMBORA_TEST_NOISY")
    data = log.read_bytes()
    assert TRUNCATION_NOTICE in data
    assert len(data) < 64 * 1024 + 1024


async def test_missing_buildctl(tmp_path: Path) -> None:
    with pytest.raises(BuildFailedError, match="not installed"):
        await run(tmp_path, settings(tmp_path, buildctl_path="/nonexistent/buildctl"))


def test_fake_is_executable() -> None:
    assert Path(FAKE).stat().st_mode & 0o111
    assert sys.executable
