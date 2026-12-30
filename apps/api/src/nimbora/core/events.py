"""In-process domain events.

Lets a lower module announce something (e.g. "this environment is being deleted") without
importing the higher modules that need to react. Handlers run in the caller's transaction, in
registration order, and must not commit.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy.ext.asyncio import AsyncSession

EventName = Literal["environment.deleting", "project.deleting", "cloud_connection.deleting"]


@dataclass(frozen=True)
class ResourceDeleting:
    org_id: uuid.UUID
    project_id: uuid.UUID
    environment_ids: tuple[uuid.UUID, ...]


@dataclass(frozen=True)
class ConnectionDeleting:
    """Handlers may raise a NimboraError to refuse (e.g. infrastructure still exists)."""

    org_id: uuid.UUID
    connection_id: uuid.UUID


Handler = Callable[[AsyncSession, Any], Awaitable[None]]
_handlers: dict[str, list[Handler]] = defaultdict(list)


def subscribe(event: EventName, handler: Handler) -> None:
    if handler not in _handlers[event]:
        _handlers[event].append(handler)


async def emit(
    event: EventName, db: AsyncSession, payload: ResourceDeleting | ConnectionDeleting
) -> None:
    for handler in list(_handlers[event]):
        await handler(db, payload)
