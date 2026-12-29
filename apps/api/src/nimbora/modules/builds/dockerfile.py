"""Generate Dockerfiles from a confirmed app spec.

Instruction text is fixed. Spec values only appear as JSON strings in exec-form arrays, as
validated image tags, or as integers, so a value cannot inject Dockerfile instructions.
"""

from __future__ import annotations

import json
import re
import shlex
from dataclasses import dataclass

from nimbora.modules.detection.spec import AppSpecFields

NODE_DEFAULT = "22"
PYTHON_DEFAULT = "3.13"
GO_DEFAULT = "1.25"
NGINX = "nginxinc/nginx-unprivileged:1.29-alpine"
DISTROLESS = "gcr.io/distroless/static-debian12:nonroot"
UV_IMAGE = "ghcr.io/astral-sh/uv:0.13"
EXTRA_IGNORES = (".git", ".env", ".env.*", "!.env.example")


class DockerfileError(Exception):
    """Messages are safe to show users."""


@dataclass(frozen=True)
class GeneratedBuild:
    """What to hand to BuildKit."""

    dockerfile: str | None  # None: use the repository's Dockerfile
    repo_dockerfile: str | None = None  # path inside the context when dockerfile is None
    port: int | None = None


def _q(value: str) -> str:
    return json.dumps(value)


def _sh(command: str) -> str:
    return f'["sh", "-c", {_q(command)}]'


def _version(value: str | None, pattern: str, default: str) -> str:
    if value:
        cleaned = value.strip().lstrip("v=^~>< ")
        match = re.match(pattern, cleaned)
        if match:
            return match.group(0)
    return default


def node_major(value: str | None) -> str:
    return _version(value, r"^\d{1,2}", NODE_DEFAULT)


def python_version(value: str | None) -> str:
    return _version(value, r"^3\.\d{1,2}", PYTHON_DEFAULT)


def go_version(value: str | None) -> str:
    return _version(value, r"^1\.\d{1,2}", GO_DEFAULT)


def _node_stage(spec: AppSpecFields, *, as_name: str | None = None) -> list[str]:
    pm = (spec.package_manager or "npm").lower()
    base = (
        "oven/bun:1-slim"
        if pm == "bun"
        else f"node:{node_major(spec.runtime_version)}-bookworm-slim"
    )
    user = "bun" if pm == "bun" else "node"
    lines = [f"FROM {base}" + (f" AS {as_name}" if as_name else ""), "WORKDIR /app"]
    if pm in ("pnpm", "yarn"):
        lines.append('RUN ["corepack", "enable"]')
    lines += [
        f'RUN ["chown", "{user}:{user}", "/app"]',
        f"USER {user}",
        f"COPY --chown={user}:{user} . .",
    ]
    if spec.install_command:
        lines.append(f"RUN {_sh(spec.install_command)}")
    if spec.build_command:
        lines.append(f"RUN {_sh(spec.build_command)}")
    return lines


def _static_from(source_dir: str, *, from_stage: str | None) -> list[str]:
    src = source_dir.strip("/")
    if src in ("", "."):
        source = f"--from={from_stage} /app/" if from_stage else "."
    else:
        source = f"--from={from_stage} /app/{src}/" if from_stage else f"{src}/"
    return [f"FROM {NGINX}", f"COPY {source} /usr/share/nginx/html/", "EXPOSE 8080"]


def _require_start(spec: AppSpecFields) -> str:
    if not spec.start_command:
        raise DockerfileError("Set a start command before building.")
    return spec.start_command


def generate(spec: AppSpecFields) -> GeneratedBuild:
    runtime = spec.runtime
    if runtime is None:
        raise DockerfileError("Choose a runtime before building.")

    if runtime == "docker":
        return GeneratedBuild(
            dockerfile=None, repo_dockerfile=spec.dockerfile or "Dockerfile", port=spec.port
        )

    if runtime == "static":
        return GeneratedBuild(
            "\n".join([*_static_from(spec.output_directory or ".", from_stage=None), ""]), port=8080
        )

    if runtime == "node":
        if spec.output_directory and not spec.start_command:
            lines = [
                *_node_stage(spec, as_name="build"),
                *_static_from(spec.output_directory, from_stage="build"),
            ]
            return GeneratedBuild("\n".join([*lines, ""]), port=8080)
        start = _require_start(spec)
        port = spec.port or 3000
        lines = [
            *_node_stage(spec),
            "ENV NODE_ENV=production",
            f"ENV PORT={port}",
            f"EXPOSE {port}",
            f"CMD {_sh(start)}",
        ]
        return GeneratedBuild("\n".join([*lines, ""]), port=port)

    if runtime == "python":
        start = _require_start(spec)
        port = spec.port or 8000
        pm = (spec.package_manager or "pip").lower()
        lines = [
            f"FROM python:{python_version(spec.runtime_version)}-slim",
            "ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 "
            "PIP_DISABLE_PIP_VERSION_CHECK=1",
        ]
        if pm == "uv":
            lines.append(f"COPY --from={UV_IMAGE} /uv /usr/local/bin/uv")
        elif pm == "poetry":
            lines.append('RUN ["pip", "install", "poetry"]')
        lines += [
            'RUN ["useradd", "--create-home", "--uid", "10001", "app"]',
            "WORKDIR /app",
            'RUN ["chown", "app:app", "/app"]',
            "USER app",
            # pip installs into the user's site-packages; put its scripts on PATH.
            "ENV PATH=/home/app/.local/bin:$PATH",
            "COPY --chown=app:app . .",
        ]
        if spec.install_command:
            install = spec.install_command
            if pm == "pip" and install.startswith("pip install") and "--user" not in install:
                install = install.replace("pip install", "pip install --user", 1)
            lines.append(f"RUN {_sh(install)}")
        if spec.build_command:
            lines.append(f"RUN {_sh(spec.build_command)}")
        lines += [f"ENV PORT={port}", f"EXPOSE {port}", f"CMD {_sh(start)}"]
        return GeneratedBuild("\n".join([*lines, ""]), port=port)

    if runtime == "go":
        start = _require_start(spec)
        port = spec.port or 8080
        try:
            argv = shlex.split(start)
        except ValueError as exc:
            raise DockerfileError("The start command could not be parsed.") from exc
        if not argv or not argv[0].startswith("/app/"):
            raise DockerfileError(
                "For Go, the start command must run the built binary under /app/ "
                "(for example /app/server); the runtime image has no shell."
            )
        lines = [
            f"FROM golang:{go_version(spec.runtime_version)}-bookworm AS build",
            "ENV CGO_ENABLED=0",
            "WORKDIR /src",
            'RUN ["mkdir", "-p", "/app"]',
            "COPY . .",
        ]
        if spec.install_command:
            lines.append(f"RUN {_sh(spec.install_command)}")
        lines.append(f"RUN {_sh(spec.build_command or 'go build -o /app/server .')}")
        lines += [
            f"FROM {DISTROLESS}",
            "COPY --from=build /app /app",
            "USER nonroot",
            f"ENV PORT={port}",
            f"EXPOSE {port}",
            f"CMD {json.dumps(argv)}",
        ]
        return GeneratedBuild("\n".join([*lines, ""]), port=port)

    raise DockerfileError(f"Unsupported runtime: {runtime}")  # pragma: no cover - schema-guarded


def dockerignore(existing: str | None) -> str:
    """The repository's .dockerignore plus rules that keep secrets and git history out of images."""
    lines = (existing or "").splitlines()
    for rule in EXTRA_IGNORES:
        if rule not in lines:
            lines.append(rule)
    return "\n".join(lines) + "\n"
