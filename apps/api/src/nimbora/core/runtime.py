"""Process-wide resources shared by request handlers, created in the app lifespan."""

from __future__ import annotations

from dataclasses import dataclass
from typing import cast

from fastapi import Request
from redis.asyncio import Redis

from nimbora.core.artifacts import LocalArtifactStore
from nimbora.core.config import Settings
from nimbora.core.db import Database
from nimbora.core.redis_client import create_redis
from nimbora.core.temporal import TemporalConnection


@dataclass(frozen=True, slots=True)
class Runtime:
    settings: Settings
    db: Database
    redis: Redis
    artifacts: LocalArtifactStore
    temporal: TemporalConnection

    @classmethod
    def create(cls, settings: Settings) -> Runtime:
        return cls(
            settings=settings,
            db=Database.from_settings(settings),
            redis=create_redis(settings),
            artifacts=LocalArtifactStore(settings.artifacts_dir),
            temporal=TemporalConnection(settings),
        )

    async def close(self) -> None:
        await self.redis.aclose()
        await self.db.dispose()


def get_runtime(request: Request) -> Runtime:
    """FastAPI dependency returning the runtime stored on ``app.state``."""
    return cast(Runtime, request.app.state.runtime)
