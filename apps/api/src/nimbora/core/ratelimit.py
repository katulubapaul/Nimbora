"""Fixed-window rate limiting in Redis. Fails closed: if Redis is down, the request is refused."""

from __future__ import annotations

import hashlib
import time

from redis.asyncio import Redis
from redis.exceptions import RedisError

from nimbora.core.errors import RateLimitedError, ServiceUnavailableError
from nimbora.core.logging import get_logger

_log = get_logger("nimbora.ratelimit")


class RateLimiter:
    def __init__(self, redis: Redis) -> None:
        self._redis = redis

    async def hit(self, name: str, identifier: str, *, limit: int, window_seconds: int) -> None:
        """Count one attempt; raise ``RateLimitedError`` once over ``limit`` in this window."""
        now = time.time()
        window = int(now // window_seconds)
        # Hash identifiers so emails and IPs are not stored in clear text in Redis.
        digest = hashlib.sha256(identifier.encode()).hexdigest()[:32]
        key = f"rl:{name}:{digest}:{window}"
        try:
            pipe = self._redis.pipeline(transaction=True)
            pipe.incr(key)
            pipe.expire(key, window_seconds)
            count, _ = await pipe.execute()
        except (RedisError, OSError) as exc:
            _log.warning("rate_limiter_unavailable", limiter=name, error_type=type(exc).__name__)
            raise ServiceUnavailableError("Rate limiting is unavailable; try again later.") from exc
        if int(count) > limit:
            retry_after = max(1, int((window + 1) * window_seconds - now))
            raise RateLimitedError(retry_after=retry_after)
