"""Observation workflow payloads (standard library only)."""

from __future__ import annotations

from dataclasses import dataclass

ACT_READ = "observe.read"
USER_FACING_ERROR = "UserFacingError"


@dataclass(frozen=True)
class ReadRequest:
    """One read. The worker writes the result to the artifact store under ``result_key`` (so
    app logs never enter Temporal's history) and returns the key."""

    kind: str  # "logs" | "metrics"
    org_id: str
    environment_id: str
    result_key: str
    since_seconds: int = 3600  # logs: how far back
    limit: int = 500  # logs: at most this many lines
    search: str = ""  # logs: literal text, case-insensitive locally
    window_seconds: int = 3600  # metrics: chart window
