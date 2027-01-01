"""Alert workflow payloads (standard library only)."""

from __future__ import annotations

from dataclasses import dataclass

ACT_TARGETS = "alerts.targets"
ACT_CHECK = "alerts.check_environment"
ACT_DELIVER = "alerts.deliver"
ACT_TEST = "alerts.test_channel"
USER_FACING_ERROR = "UserFacingError"


@dataclass(frozen=True)
class EnvironmentRef:
    org_id: str
    environment_id: str


@dataclass(frozen=True)
class EventRef:
    org_id: str
    event_id: str


@dataclass(frozen=True)
class ChannelRef:
    org_id: str
    channel_id: str


@dataclass(frozen=True)
class TestOutcome:
    ok: bool
    error: str | None
