"""Cloud connection workflow payloads (standard library only)."""

from __future__ import annotations

from dataclasses import dataclass

ACT_VERIFY = "providers.verify_connection"
ACT_FAIL = "providers.mark_verify_failed"


@dataclass(frozen=True)
class VerifyInput:
    connection_id: str
    org_id: str
    role_arn: str  # the ARN this verification is for; a later edit makes the result stale


@dataclass(frozen=True)
class VerifyFailure:
    connection_id: str
    org_id: str
    role_arn: str
    message: str
