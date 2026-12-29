"""Redis-compatible client (Redis or Valkey). Used for caches and coordination, never as truth."""

from __future__ import annotations

from redis.asyncio import Redis

from nimbora.core.config import Settings


def create_redis(settings: Settings) -> Redis:
    return Redis.from_url(
        settings.redis_url.get_secret_value(),
        socket_timeout=settings.redis_socket_timeout_seconds,
        socket_connect_timeout=settings.redis_socket_timeout_seconds,
        health_check_interval=30,
        decode_responses=True,
    )


async def ping(client: Redis) -> None:
    await client.ping()
