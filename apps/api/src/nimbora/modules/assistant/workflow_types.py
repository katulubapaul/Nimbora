"""Assistant workflow payloads (standard library only)."""

from __future__ import annotations

from dataclasses import dataclass

ACT_EXPLAIN = "assistant.explain"


@dataclass(frozen=True)
class ExplainRef:
    org_id: str
    explanation_id: str


ACT_ANSWER = "assistant.answer"


@dataclass(frozen=True)
class TurnRef:
    org_id: str
    turn_id: str
