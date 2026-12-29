"""Password policy and Argon2id hashing.

Hashing is CPU- and memory-heavy (64 MiB per hash with argon2-cffi defaults), so it runs in a
worker thread with a small concurrency cap. That keeps the event loop responsive and bounds
memory under a burst of login attempts.
"""

from __future__ import annotations

import anyio
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

MIN_LENGTH = 12
MAX_LENGTH = 128  # Upper bound prevents hashing-cost abuse with huge inputs.
_MAX_CONCURRENT_HASHES = 4

_hasher = PasswordHasher()
_limiter: anyio.CapacityLimiter | None = None
_dummy_hash: str | None = None


def _get_limiter() -> anyio.CapacityLimiter:
    global _limiter
    if _limiter is None:
        _limiter = anyio.CapacityLimiter(_MAX_CONCURRENT_HASHES)
    return _limiter


def policy_violation(password: str, *, email: str) -> str | None:
    """Return a human-readable reason the password is unacceptable, or None."""
    if len(password) < MIN_LENGTH:
        return f"Password must be at least {MIN_LENGTH} characters."
    if len(password) > MAX_LENGTH:
        return f"Password must be at most {MAX_LENGTH} characters."
    if password.strip().lower() == email.strip().lower():
        return "Password must not be the same as the email address."
    return None


async def hash_password(password: str) -> str:
    return await anyio.to_thread.run_sync(_hasher.hash, password, limiter=_get_limiter())


async def verify_password(password_hash: str, password: str) -> bool:
    def _verify() -> bool:
        try:
            return _hasher.verify(password_hash, password)
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            return False

    return await anyio.to_thread.run_sync(_verify, limiter=_get_limiter())


async def burn_verification_time(password: str) -> None:
    """Verify against a dummy hash so unknown emails take as long as wrong passwords."""
    global _dummy_hash
    if _dummy_hash is None:
        _dummy_hash = await hash_password("nimbora-dummy-password-for-timing")
    await verify_password(_dummy_hash, password)


def needs_rehash(password_hash: str) -> bool:
    return _hasher.check_needs_rehash(password_hash)
