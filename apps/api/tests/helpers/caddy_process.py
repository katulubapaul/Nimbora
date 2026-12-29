"""Run a real Caddy binary for tests (NIMBORA_TEST_CADDY or `caddy` on PATH)."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import socket
from dataclasses import dataclass
from pathlib import Path

import httpx

from nimbora.agent.caddy import base_config

CADDY = os.environ.get("NIMBORA_TEST_CADDY") or shutil.which("caddy")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@dataclass
class CaddyProcess:
    admin_url: str
    proxy_url: str
    proc: asyncio.subprocess.Process


async def start_caddy(workdir: Path) -> CaddyProcess:
    assert CADDY, "Caddy is required (set NIMBORA_TEST_CADDY)"
    admin, listen = free_port(), free_port()
    config = base_config(
        f"127.0.0.1:{admin}", [f"127.0.0.1:{admin}"], f"127.0.0.1:{listen}", "apps"
    )
    path = workdir / "caddy.json"
    path.write_text(json.dumps(config))
    env = {
        **os.environ,
        "XDG_DATA_HOME": str(workdir),
        "XDG_CONFIG_HOME": str(workdir),
        "HOME": str(workdir),
    }
    proc = await asyncio.create_subprocess_exec(
        CADDY,
        "run",
        "--config",
        str(path),
        env=env,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    async with httpx.AsyncClient() as client:
        for _ in range(100):
            try:
                if (await client.get(f"http://127.0.0.1:{admin}/config/")).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            await asyncio.sleep(0.05)
    return CaddyProcess(f"http://127.0.0.1:{admin}", f"http://127.0.0.1:{listen}", proc)


async def stop_caddy(c: CaddyProcess) -> None:
    c.proc.terminate()
    await c.proc.wait()
