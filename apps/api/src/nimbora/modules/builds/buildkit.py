"""Run ``buildctl`` against a remote BuildKit daemon.

The argument list is fixed (no shell). Registry credentials go into a private DOCKER_CONFIG file
(mode 0600) and never appear on the command line or in logs. Output streams into a capped log
file. Timeouts and cancellation kill the process group, which makes BuildKit cancel the build.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import os
import re
import signal
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from nimbora.core.config import Settings
from nimbora.core.logging import get_logger

_log = get_logger("nimbora.buildkit")
_DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
_HEARTBEAT_SECONDS = 2  # also how quickly a cancel request reaches the build
TRUNCATION_NOTICE = b"\n[nimbora] Log limit reached; further output was discarded.\n"


class BuildFailedError(Exception):
    """Messages are safe to show users."""


@dataclass(frozen=True)
class BuildOutput:
    digest: str
    log_bytes: int


def image_name(settings: Settings, org_id: str, project_id: str, build_id: str) -> str:
    return f"{settings.registry}/{settings.registry_prefix}/{org_id}/{project_id}:{build_id}"


def _docker_config(settings: Settings, directory: Path) -> None:
    directory.mkdir(mode=0o700)
    auths = {}
    if settings.registry_username and settings.registry_password:
        raw = f"{settings.registry_username}:{settings.registry_password.get_secret_value()}"
        auths[settings.registry] = {"auth": base64.b64encode(raw.encode()).decode()}
    path = directory / "config.json"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({"auths": auths}, f)


def build_argv(
    settings: Settings,
    *,
    context_dir: Path,
    dockerfile_dir: Path,
    dockerfile_name: str,
    image: str,
    metadata_file: Path,
) -> list[str]:
    output = f"type=image,name={image},push=true"
    if settings.registry_insecure:
        output += ",registry.insecure=true"
    return [
        settings.buildctl_path,
        "--addr",
        settings.buildkit_addr or "",
        "build",
        "--progress=plain",
        "--frontend",
        "dockerfile.v0",
        "--local",
        f"context={context_dir}",
        "--local",
        f"dockerfile={dockerfile_dir}",
        "--opt",
        f"filename={dockerfile_name}",
        "--output",
        output,
        "--metadata-file",
        str(metadata_file),
    ]


class _CappedLog:
    def __init__(self, path: Path, cap: int, secrets: list[bytes]) -> None:
        self.path = path
        self.cap = cap
        self.secrets = [s for s in secrets if s]
        self.written = 0
        self.truncated = False
        self._file = path.open("ab")

    def write(self, chunk: bytes) -> None:
        for secret in self.secrets:
            chunk = chunk.replace(secret, b"[REDACTED]")
        if self.truncated:
            return
        room = self.cap - self.written
        if len(chunk) > room:
            chunk = chunk[: max(room, 0)] + TRUNCATION_NOTICE
            self.truncated = True
        self._file.write(chunk)
        self._file.flush()
        self.written += len(chunk)

    def note(self, text: str) -> None:
        self._file.write(f"[nimbora] {text}\n".encode())
        self._file.flush()

    def close(self) -> int:
        self._file.close()
        return self.path.stat().st_size


async def _kill(proc: asyncio.subprocess.Process) -> None:
    with contextlib.suppress(ProcessLookupError):
        os.killpg(proc.pid, signal.SIGTERM)
    try:
        await asyncio.wait_for(proc.wait(), timeout=10)
    except TimeoutError:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
        await proc.wait()


async def run_build(
    settings: Settings,
    *,
    context_dir: Path,
    dockerfile_dir: Path,
    dockerfile_name: str,
    image: str,
    log_path: Path,
    heartbeat: Callable[[], None],
) -> BuildOutput:
    if not settings.buildkit_addr:
        raise BuildFailedError("Builds are not configured on this instance.")
    with tempfile.TemporaryDirectory(prefix="nimbora-buildctl-") as tmp:
        tmp_path = Path(tmp)
        _docker_config(settings, tmp_path / "docker")
        metadata = tmp_path / "metadata.json"
        argv = build_argv(
            settings,
            context_dir=context_dir,
            dockerfile_dir=dockerfile_dir,
            dockerfile_name=dockerfile_name,
            image=image,
            metadata_file=metadata,
        )
        env = {
            "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
            "HOME": tmp,
            "DOCKER_CONFIG": str(tmp_path / "docker"),
        }
        secret = (
            settings.registry_password.get_secret_value().encode()
            if settings.registry_password
            else b""
        )
        log = _CappedLog(log_path, settings.build_log_max_bytes, [secret])
        log.note(f"Building {image}")
        try:
            proc = await asyncio.create_subprocess_exec(
                *argv,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                env=env,
                start_new_session=True,
            )
        except FileNotFoundError as exc:
            log.close()
            raise BuildFailedError(
                "The build tool (buildctl) is not installed on the worker."
            ) from exc

        stdout = proc.stdout
        if stdout is None:  # pragma: no cover - PIPE always provides it
            raise BuildFailedError("Could not read build output.")

        async def pump() -> None:
            while chunk := await stdout.read(64 * 1024):
                log.write(chunk)
            await proc.wait()

        async def beat() -> None:
            while True:
                heartbeat()
                await asyncio.sleep(_HEARTBEAT_SECONDS)

        beater = asyncio.create_task(beat())
        try:
            await asyncio.wait_for(pump(), timeout=settings.build_timeout_seconds)
        except TimeoutError:
            await _kill(proc)
            log.note("Build timed out.")
            log.close()
            minutes = settings.build_timeout_seconds // 60
            raise BuildFailedError(f"The build timed out after {minutes} minutes.") from None
        except asyncio.CancelledError:
            await _kill(proc)
            log.note("Build canceled.")
            log.close()
            raise
        finally:
            beater.cancel()

        if proc.returncode != 0:
            log.note(f"buildctl exited with status {proc.returncode}.")
            log.close()
            raise BuildFailedError("The build failed. See the build log for details.")

        try:
            digest = json.loads(metadata.read_text()).get("containerimage.digest", "")
        except (OSError, ValueError):
            digest = ""
        if not _DIGEST.fullmatch(str(digest)):
            log.note("BuildKit did not report an image digest.")
            log.close()
            raise BuildFailedError("The image was built but BuildKit did not report a digest.")
        log.note(f"Pushed {image}@{digest}")
        size = log.close()
        return BuildOutput(digest=str(digest), log_bytes=size)
