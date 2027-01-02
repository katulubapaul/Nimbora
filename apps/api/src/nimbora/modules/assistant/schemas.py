from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints

from nimbora.modules.assistant.prompt import MAX_QUESTION_CHARS


class ExplanationOut(BaseModel):
    id: uuid.UUID
    target_type: Literal["build", "deployment"]
    target_id: uuid.UUID
    status: Literal["queued", "running", "succeeded", "failed"]
    content: str | None  # plain text, AI-generated
    provider: str | None
    model: str | None
    input_chars: int
    redactions: int  # how many secrets were removed before sending
    error: str | None
    created_at: datetime
    finished_at: datetime | None


class AssistantStatusOut(BaseModel):
    available: bool  # configured on this instance and turned on for this organization
    configured: bool
    enabled: bool  # the organization's setting
    provider: str | None
    model: str | None
    reason: str | None
    source: Literal["instance", "organization"] = "instance"


class QuestionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_QUESTION_CHARS)
    ]


class ToolCallOut(BaseModel):
    name: str
    kind: Literal["read", "propose"] | None  # None: the model asked for a tool that does not exist
    arguments: dict[str, Any]
    ok: bool
    summary: str
    proposal_id: uuid.UUID | None = None


class TurnOut(BaseModel):
    id: uuid.UUID
    question: str
    status: Literal["queued", "running", "succeeded", "failed"]
    answer: str | None  # plain text, AI-generated
    tool_calls: list[ToolCallOut]
    provider: str | None
    model: str | None
    input_chars: int
    redactions: int
    error: str | None
    requested_by_user_id: uuid.UUID | None
    created_at: datetime
    finished_at: datetime | None


ProposalKind = Literal[
    "set_variable", "delete_variable", "rollback", "database_size", "create_alert_rule", "app_size"
]
ProposalStatus = Literal["open", "approved", "rejected", "expired"]


class ProposalOut(BaseModel):
    id: uuid.UUID
    conversation_id: uuid.UUID
    turn_id: uuid.UUID
    kind: ProposalKind
    payload: dict[str, Any]  # validated when proposed; what approval will do
    reason: str  # written by the AI: untrusted
    status: ProposalStatus
    permission: str  # what approving it needs
    result: dict[str, Any]  # after approval: the deployment or plan it started
    error: str | None  # why the last approval attempt failed
    proposed_for_user_id: uuid.UUID | None
    decided_by_user_id: uuid.UUID | None
    decided_at: datetime | None
    auto_approved: bool  # applied under the organization's policy, not by a person
    expires_at: datetime
    created_at: datetime


class ConversationSummary(BaseModel):
    id: uuid.UUID
    title: str
    created_by_user_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class ConversationOut(ConversationSummary):
    turns: list[TurnOut]  # oldest first
    proposals: list[ProposalOut]


class ConversationsOut(BaseModel):
    conversations: list[ConversationSummary]  # newest first, at most 50


class ProposalsOut(BaseModel):
    proposals: list[ProposalOut]  # newest first


class EndpointIn(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    base_url: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
    model: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    # Omit to keep the stored key; an empty string removes it.
    api_key: Annotated[str, StringConstraints(max_length=1000)] | None = None


class EndpointOut(BaseModel):
    allowed: bool  # the instance lets organizations use their own endpoints
    private_networks: bool  # the instance lets them be on private networks (and plain http)
    configured: bool
    host: str | None
    model: str | None
    has_key: bool  # the key itself is never returned
    updated_at: datetime | None
