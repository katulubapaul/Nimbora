"""What the deploy agent is willing to do. Pure functions, unit-tested."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from typing import Any

from nimbora.core.config import Settings
from nimbora.core.env_names import env_problem

_DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
_LABEL = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")
MANAGED = "nimbora.managed"


class PolicyError(Exception):
    """The request is not allowed. Messages are safe to show."""


@dataclass(frozen=True)
class ImageRef:
    build_repository: str  # as recorded by builds: registry:5000/nimbora/<org>/<project>
    pull_repository: str  # as the Docker host reaches the registry
    digest: str

    @property
    def pull_ref(self) -> str:
        return f"{self.pull_repository}@{self.digest}"


def parse_image(settings: Settings, image: str, org_id: uuid.UUID) -> ImageRef:
    """Accept only digest-pinned images of this organization from the configured registry."""
    name, sep, digest = image.partition("@")
    if not sep or not _DIGEST.fullmatch(digest):
        raise PolicyError("Images must be pinned by sha256 digest.")
    head, _, last = name.rpartition("/")
    repository = f"{head}/{last.split(':', 1)[0]}"  # drop the tag; the digest pins the image
    expected_prefix = f"{settings.registry}/{settings.registry_prefix}/{org_id}/"
    if not repository.startswith(expected_prefix):
        raise PolicyError("Only images built by Nimbora for this organization can be deployed.")
    rest = repository[len(expected_prefix) :]
    try:
        uuid.UUID(rest)
    except ValueError as exc:
        raise PolicyError("Unexpected image name.") from exc
    pull_host = settings.agent_pull_registry or settings.registry
    pull_repository = pull_host + repository[len(settings.registry) :]
    return ImageRef(repository, pull_repository, digest)


def check_user(user: str) -> None:
    """Refuse images that run as root (empty user means root)."""
    name = user.split(":", 1)[0].strip()
    if name in ("", "0", "root"):
        raise PolicyError(
            "The image runs as root. Add a USER instruction with a non-root user to the Dockerfile."
        )


def check_hostname(settings: Settings, hostname: str) -> None:
    suffix = "." + settings.apps_domain
    if not hostname.endswith(suffix) or len(hostname) > 253:
        raise PolicyError("Hostname is outside the apps domain.")
    labels = hostname[: -len(suffix)].split(".")
    if not labels or not all(_LABEL.fullmatch(label) for label in labels):
        raise PolicyError("Invalid hostname.")


def org_network(org_id: uuid.UUID) -> str:
    return f"nimbora-org-{org_id}"


def container_name(deployment_id: uuid.UUID) -> str:
    """One container per deployment. Also its DNS name on the org network, so it must stay a
    valid DNS label (at most 63 characters): Caddy and the health check dial it by name."""
    return f"nimbora-app-{deployment_id.hex}"


def is_managed_name(name: str) -> bool:
    return bool(re.fullmatch(r"nimbora-app-[0-9a-f]{32}", name))


def labels(
    org_id: uuid.UUID, project_id: uuid.UUID, environment_id: uuid.UUID, deployment_id: uuid.UUID
) -> dict[str, str]:
    return {
        MANAGED: "true",
        "nimbora.org": str(org_id),
        "nimbora.project": str(project_id),
        "nimbora.environment": str(environment_id),
        "nimbora.deployment": str(deployment_id),
    }


def check_env(env: dict[str, str]) -> None:
    """The app's own variables: valid names, no overrides of what Nimbora sets, within limits."""
    problem = env_problem(env)
    if problem:
        raise PolicyError(problem)


def container_body(
    settings: Settings, *, image: str, port: int, network: str, container_labels: dict[str, str],
    env: dict[str, str] | None = None,
) -> dict[str, Any]:  # fmt: skip
    """The only container configuration the agent ever creates."""
    app_env = env or {}
    check_env(app_env)
    return {
        "Image": image,
        "Env": [f"{k}={v}" for k, v in sorted(app_env.items())] + [f"PORT={port}"],
        "ExposedPorts": {f"{port}/tcp": {}},
        "Labels": container_labels,
        "HostConfig": {
            "Privileged": False,
            "CapDrop": ["ALL"],
            "SecurityOpt": ["no-new-privileges:true"],
            "Memory": settings.app_memory_mb * 1024 * 1024,
            "NanoCpus": int(settings.app_cpus * 1_000_000_000),
            "PidsLimit": settings.app_pids_limit,
            "Tmpfs": {"/tmp": "rw,nosuid,nodev,size=64m"},  # noqa: S108 - tmpfs in the app container
            "RestartPolicy": {"Name": "unless-stopped"},
            "NetworkMode": network,
            "LogConfig": {"Type": "json-file", "Config": {"max-size": "10m", "max-file": "3"}},
            "Binds": [],
            "Mounts": [],
            "PortBindings": {},
            "PublishAllPorts": False,
        },
        "NetworkingConfig": {"EndpointsConfig": {network: {}}},
    }


def usage(stats: dict[str, Any]) -> dict[str, float | int | None]:
    """CPU percent (of the whole host, like `docker stats`), memory, and processes."""
    cpu, pre = stats.get("cpu_stats") or {}, stats.get("precpu_stats") or {}
    total = (cpu.get("cpu_usage") or {}).get("total_usage", 0)
    pre_total = (pre.get("cpu_usage") or {}).get("total_usage", 0)
    system, pre_system = cpu.get("system_cpu_usage", 0), pre.get("system_cpu_usage", 0)
    cpus = (
        cpu.get("online_cpus") or len((cpu.get("cpu_usage") or {}).get("percpu_usage") or []) or 1
    )
    cpu_percent = None
    if system > pre_system and total >= pre_total and pre_system:
        cpu_percent = round((total - pre_total) / (system - pre_system) * cpus * 100, 2)
    mem = stats.get("memory_stats") or {}
    detail = mem.get("stats") or {}
    used = mem.get("usage")
    if used is not None:  # what `docker stats` shows: page cache excluded
        used -= detail.get("inactive_file", detail.get("total_inactive_file", 0))
    return {
        "cpu_percent": cpu_percent,
        "memory_bytes": used,
        "memory_limit_bytes": mem.get("limit"),
        "pids": (stats.get("pids_stats") or {}).get("current"),
    }
