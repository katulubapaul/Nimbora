"""Run a real container registry (distribution) with htpasswd auth for tests.

Set NIMBORA_TEST_REGISTRY to the `registry` binary (CI installs it; checksum-verified).
"""

from __future__ import annotations

import asyncio
import os
import shutil
from dataclasses import dataclass
from pathlib import Path

import bcrypt
import httpx

from tests.helpers.caddy_process import free_port

REGISTRY = os.environ.get("NIMBORA_TEST_REGISTRY") or shutil.which("registry")
USER, PASSWORD = "nimbora", "test-registry-password"


@dataclass
class RegistryProcess:
    host: str  # host:port, as Nimbora's settings.registry
    proc: asyncio.subprocess.Process

    @property
    def url(self) -> str:
        return f"http://{self.host}"


async def start_registry(workdir: Path) -> RegistryProcess:
    assert REGISTRY, "set NIMBORA_TEST_REGISTRY"
    port = free_port()
    (workdir / "htpasswd").write_text(
        f"{USER}:{bcrypt.hashpw(PASSWORD.encode(), bcrypt.gensalt(rounds=4)).decode()}\n"
    )
    config = workdir / "registry.yml"
    config.write_text(
        "version: 0.1\n"
        "log:\n  level: error\n"
        f"storage:\n  filesystem:\n    rootdirectory: {workdir / 'data'}\n"
        f"http:\n  addr: 127.0.0.1:{port}\n"
        f"auth:\n  htpasswd:\n    realm: nimbora\n    path: {workdir / 'htpasswd'}\n"
    )
    proc = await asyncio.create_subprocess_exec(
        REGISTRY, "serve", str(config),
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
        env={**os.environ, "OTEL_TRACES_EXPORTER": "none"},
    )  # fmt: skip
    async with httpx.AsyncClient() as client:
        for _ in range(200):
            try:
                if (await client.get(f"http://127.0.0.1:{port}/v2/")).status_code == 401:
                    break
            except httpx.HTTPError:
                pass
            await asyncio.sleep(0.05)
    return RegistryProcess(f"127.0.0.1:{port}", proc)


async def stop_registry(r: RegistryProcess) -> None:
    r.proc.terminate()
    await r.proc.wait()
