"""App sizes for environments on ECS Fargate (shared by the API, the worker, and the assistant).

Each size is a valid Fargate CPU and memory pair. Local Docker deployments ignore sizes.
"""

from __future__ import annotations

from typing import Literal

AppSize = Literal["small", "medium", "large", "xlarge"]
# (CPU units, memory MiB): 1024 CPU units are one vCPU.
SIZES: dict[str, tuple[int, int]] = {
    "small": (256, 512),
    "medium": (512, 1024),
    "large": (1024, 2048),
    "xlarge": (2048, 4096),
}
DEFAULT_SIZE = "small"
MAX_TASKS = 4


def describe(size: str, tasks: int) -> str:
    cpu, memory = SIZES[size]
    return f"{size} ({cpu / 1024:g} vCPU, {memory} MiB) x {tasks}"
