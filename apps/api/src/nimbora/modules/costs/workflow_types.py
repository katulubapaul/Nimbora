"""Cost workflow payloads (standard library only)."""

from __future__ import annotations

from dataclasses import dataclass

ACT_CONNECTIONS = "costs.connections"
ACT_REFRESH = "costs.refresh"


@dataclass(frozen=True)
class ConnectionRef:
    org_id: str
    connection_id: str
