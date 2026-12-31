"""Worker only: run Trivy against an image in Nimbora's registry and summarize the result."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from nimbora.core.config import Settings

MAX_FINDINGS = 500
MAX_OUTPUT_BYTES = 64 * 1024 * 1024
_ORDER = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3, "UNKNOWN": 4}


class ScanError(Exception):
    """Messages are safe to show (no credentials: they only travel in the environment)."""


@dataclass
class Summary:
    counts: dict[str, int] = field(default_factory=lambda: dict.fromkeys(_ORDER, 0))
    findings: list[dict[str, Any]] = field(default_factory=list)
    total: int = 0


def summarize(report: dict[str, Any]) -> Summary:
    """Counts per severity and the findings, most severe first (deduplicated)."""
    seen: set[tuple[str, str, str]] = set()
    rows: list[dict[str, Any]] = []
    for result in report.get("Results") or []:
        for v in result.get("Vulnerabilities") or []:
            key = (
                str(v.get("VulnerabilityID")),
                str(v.get("PkgName")),
                str(v.get("InstalledVersion")),
            )
            if key in seen:
                continue
            seen.add(key)
            severity = str(v.get("Severity", "UNKNOWN")).upper()
            rows.append(
                {
                    "id": key[0][:60],
                    "package": key[1][:200],
                    "installed": key[2][:100],
                    "fixed": (str(v["FixedVersion"])[:200] if v.get("FixedVersion") else None),
                    "severity": severity.lower() if severity in _ORDER else "unknown",
                    "title": str(v.get("Title") or "")[:300] or None,
                    "url": str(v.get("PrimaryURL") or "")[:500] or None,
                    "target": str(result.get("Target") or "")[:200],
                }
            )
    summary = Summary(total=len(rows))
    for row in rows:
        summary.counts[row["severity"].upper()] += 1
    rows.sort(key=lambda r: (_ORDER[r["severity"].upper()], r["fixed"] is None, r["id"]))
    summary.findings = rows[:MAX_FINDINGS]
    return summary


def environment(settings: Settings) -> dict[str, str]:
    env = {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "HOME": str(settings.trivy_cache_dir.resolve()),
        "TRIVY_CACHE_DIR": str(settings.trivy_cache_dir.resolve()),
        "TRIVY_NO_PROGRESS": "true",
        "TRIVY_DISABLE_TELEMETRY": "true",
    }
    if settings.registry_username and settings.registry_password:
        env["TRIVY_USERNAME"] = settings.registry_username
        env["TRIVY_PASSWORD"] = settings.registry_password.get_secret_value()
    if settings.registry_insecure:
        env["TRIVY_INSECURE"] = "true"
    for name in ("HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "SSL_CERT_FILE"):
        if os.environ.get(name):
            env[name] = os.environ[name]
    return env


def image_args(settings: Settings, image: str) -> list[str]:
    args = [
        "image", "--format", "json", "--quiet", "--scanners", "vuln",
        "--timeout", f"{settings.trivy_timeout_seconds}s",
    ]  # fmt: skip
    if settings.trivy_skip_db_update:
        args.append("--skip-db-update")
    if settings.trivy_db_repository:
        args += ["--db-repository", settings.trivy_db_repository]
    return [*args, "--", image]


async def _run(
    settings: Settings, args: list[str], heartbeat: Callable[[], None] | None
) -> tuple[int, bytes, bytes]:
    settings.trivy_cache_dir.mkdir(parents=True, exist_ok=True)
    proc = await asyncio.create_subprocess_exec(
        settings.trivy_path or "trivy", *args, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE, env=environment(settings),
    )  # fmt: skip

    async def beat() -> None:
        while heartbeat is not None:
            heartbeat()
            await asyncio.sleep(10)

    beater = asyncio.create_task(beat())
    try:
        out, err = await asyncio.wait_for(
            proc.communicate(), timeout=settings.trivy_timeout_seconds + 60
        )
    except TimeoutError as exc:
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        await proc.wait()
        raise ScanError("The scan did not finish in time.") from exc
    finally:
        beater.cancel()
    if len(out) > MAX_OUTPUT_BYTES:
        raise ScanError("The scan report was too large.")
    return proc.returncode or 0, out, err


def _error_line(stderr: bytes) -> str:
    lines = [
        ln for ln in stderr.decode(errors="replace").splitlines() if "FATAL" in ln or "ERROR" in ln
    ]
    text = (lines[-1] if lines else stderr.decode(errors="replace").strip()[-300:]) or "unknown"
    # Trivy prints the image name and registry errors; never anything from the environment.
    return text.split("FATAL", 1)[-1].strip(" \t:")[:300]


async def scan(
    settings: Settings, image: str, *, heartbeat: Callable[[], None] | None = None
) -> Summary:
    code, out, err = await _run(settings, image_args(settings, image), heartbeat)
    if code != 0:
        raise ScanError(f"Trivy failed: {_error_line(err)}")
    try:
        report = json.loads(out)
    except ValueError as exc:
        raise ScanError("Trivy returned a report Nimbora could not read.") from exc
    return summarize(report)


async def version(settings: Settings) -> tuple[str | None, datetime | None]:
    """Trivy's version and when its vulnerability database was built (after a scan)."""
    code, out, _ = await _run(settings, ["version", "--format", "json"], None)
    if code != 0:
        return None, None
    try:
        data = json.loads(out)
    except ValueError:
        return None, None
    stamp = (data.get("VulnerabilityDB") or {}).get("UpdatedAt")
    updated = None
    if isinstance(stamp, str):
        with contextlib.suppress(ValueError):
            updated = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    return (str(data.get("Version"))[:40] if data.get("Version") else None), updated
