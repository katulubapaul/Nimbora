"""Process-wide resources shared by request handlers, created in the app lifespan."""

from __future__ import annotations

from dataclasses import dataclass
from typing import cast

from fastapi import Request
from redis.asyncio import Redis

from nimbora.core.config import Settings
from nimbora.core.db import Database


@dataclass(frozen=True, slots=True)
class Runtime:
    settings: Settings
    db: Database
    redis: Redis

    async def close(self) -> None:
        await self.redis.aclose()
        await self.db.dispose()


def get_runtime(request: Request) -> Runtime:
    """FastAPI dependency returning the runtime stored on ``app.state``."""
    return cast(Runtime, request.app.state.runtime)
