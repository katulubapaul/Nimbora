from __future__ import annotations

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Query, Response, status

from nimbora.core.deps import DbSession, Meta
from nimbora.core.runtime import Runtime, get_runtime
from nimbora.modules.assistant import conversations, endpoint, service
from nimbora.modules.assistant.schemas import (
    AssistantStatusOut,
    ConversationOut,
    ConversationsOut,
    EndpointIn,
    EndpointOut,
    ExplanationOut,
    ProposalOut,
    ProposalsOut,
    QuestionIn,
    TurnOut,
)
from nimbora.modules.orgs.deps import (
    DeploymentWrite,
    EnvironmentRead,
    LogsRead,
    OrgRead,
    OrgWrite,
    ProjectRead,
)

router = APIRouter(tags=["assistant"])
RuntimeDep = Annotated[Runtime, Depends(get_runtime)]
TARGET = "/orgs/{org_slug}/projects/{project_slug}/{target}/{target_id}/explanation"
TargetParam = Annotated[Literal["builds", "deployments"], Path()]


def _kind(target: str) -> Literal["build", "deployment"]:
    return "build" if target == "builds" else "deployment"


@router.get("/orgs/{org_slug}/assistant", response_model=AssistantStatusOut)
async def assistant_status(ctx: OrgRead, db: DbSession, runtime: RuntimeDep) -> AssistantStatusOut:
    return await service.status(db, ctx, runtime.settings)


# Phase 6d: the organization's own OpenAI-compatible endpoint. Members can see where their
# organization's AI requests go; admins set it (the key is write-only).
@router.get("/orgs/{org_slug}/assistant/endpoint", response_model=EndpointOut)
async def get_endpoint(ctx: OrgRead, db: DbSession, runtime: RuntimeDep) -> EndpointOut:
    return await endpoint.get(db, ctx, runtime.settings)


@router.put("/orgs/{org_slug}/assistant/endpoint", response_model=EndpointOut)
async def put_endpoint(
    body: EndpointIn, ctx: OrgWrite, db: DbSession, meta: Meta, runtime: RuntimeDep
) -> EndpointOut:
    out = await endpoint.put(db, ctx, body, settings=runtime.settings, meta=meta)
    await db.commit()
    return out


@router.delete("/orgs/{org_slug}/assistant/endpoint", status_code=204)
async def delete_endpoint(ctx: OrgWrite, db: DbSession, meta: Meta) -> Response:
    await endpoint.delete(db, ctx, meta=meta)
    await db.commit()
    return Response(status_code=204)


@router.get(TARGET, response_model=ExplanationOut)
async def get_explanation(
    project_slug: str, target: TargetParam, target_id: uuid.UUID, ctx: ProjectRead, db: DbSession
) -> ExplanationOut:
    return await service.latest(
        db, ctx, project_slug=project_slug, target=_kind(target), target_id=target_id
    )


@router.post(TARGET, response_model=ExplanationOut, status_code=status.HTTP_202_ACCEPTED)
async def explain(
    project_slug: str, target: TargetParam, target_id: uuid.UUID, ctx: DeploymentWrite,
    db: DbSession, meta: Meta, runtime: RuntimeDep,
) -> ExplanationOut:  # fmt: skip
    return await service.request(
        db, ctx, project_slug=project_slug, target=_kind(target), target_id=target_id,
        settings=runtime.settings, meta=meta, temporal=runtime.temporal,
    )  # fmt: skip


# ---------------------------------------------------------------- 6b: environment assistant
# Reading conversations needs logs:read: answers can quote the app's logs.
ENV = "/orgs/{org_slug}/projects/{project_slug}/environments/{env_name}/assistant"


@router.get(f"{ENV}/conversations", response_model=ConversationsOut)
async def list_conversations(
    project_slug: str, env_name: str, ctx: LogsRead, db: DbSession
) -> ConversationsOut:
    return await conversations.list_conversations(
        db, ctx, project_slug=project_slug, env_name=env_name
    )


@router.post(f"{ENV}/conversations", response_model=ConversationOut, status_code=202)
async def start_conversation(
    project_slug: str, env_name: str, body: QuestionIn, ctx: DeploymentWrite, db: DbSession,
    meta: Meta, runtime: RuntimeDep,
) -> ConversationOut:  # fmt: skip
    return await conversations.start_conversation(
        db, ctx, project_slug=project_slug, env_name=env_name, question=body.question,
        settings=runtime.settings, meta=meta, temporal=runtime.temporal,
    )  # fmt: skip


@router.get(f"{ENV}/conversations/{{conversation_id}}", response_model=ConversationOut)
async def get_conversation(
    project_slug: str, env_name: str, conversation_id: uuid.UUID, ctx: LogsRead, db: DbSession
) -> ConversationOut:
    return await conversations.get_conversation(
        db, ctx, project_slug=project_slug, env_name=env_name, conversation_id=conversation_id
    )


@router.post(
    f"{ENV}/conversations/{{conversation_id}}/turns", response_model=TurnOut, status_code=202
)
async def ask(
    project_slug: str, env_name: str, conversation_id: uuid.UUID, body: QuestionIn,
    ctx: DeploymentWrite, db: DbSession, meta: Meta, runtime: RuntimeDep,
) -> TurnOut:  # fmt: skip
    return await conversations.ask(
        db, ctx, project_slug=project_slug, env_name=env_name, conversation_id=conversation_id,
        question=body.question, settings=runtime.settings, meta=meta, temporal=runtime.temporal,
    )  # fmt: skip


@router.delete(f"{ENV}/conversations/{{conversation_id}}", status_code=204)
async def delete_conversation(
    project_slug: str, env_name: str, conversation_id: uuid.UUID, ctx: DeploymentWrite,
    db: DbSession, meta: Meta,
) -> Response:  # fmt: skip
    await conversations.delete_conversation(
        db, ctx, project_slug=project_slug, env_name=env_name, conversation_id=conversation_id,
        meta=meta,
    )  # fmt: skip
    return Response(status_code=204)


@router.get(f"{ENV}/proposals", response_model=ProposalsOut)
async def list_proposals(
    project_slug: str, env_name: str, ctx: LogsRead, db: DbSession,
    open_only: Annotated[bool, Query(alias="open")] = False,
) -> ProposalsOut:  # fmt: skip
    return await conversations.list_proposals(
        db, ctx, project_slug=project_slug, env_name=env_name, only_open=open_only
    )


async def _decide(
    approve: bool, project_slug: str, env_name: str, proposal_id: uuid.UUID,
    ctx: EnvironmentRead, db: DbSession, meta: Meta, runtime: Runtime,
) -> ProposalOut:  # fmt: skip
    return await conversations.decide(
        db, ctx, project_slug=project_slug, env_name=env_name, proposal_id=proposal_id,
        approve=approve, settings=runtime.settings, meta=meta, temporal=runtime.temporal,
    )  # fmt: skip


# Deciding checks the permission of the proposed change itself (and a signed-in person).
@router.post(f"{ENV}/proposals/{{proposal_id}}/approve", response_model=ProposalOut)
async def approve_proposal(
    project_slug: str, env_name: str, proposal_id: uuid.UUID, ctx: EnvironmentRead,
    db: DbSession, meta: Meta, runtime: RuntimeDep,
) -> ProposalOut:  # fmt: skip
    return await _decide(True, project_slug, env_name, proposal_id, ctx, db, meta, runtime)


@router.post(f"{ENV}/proposals/{{proposal_id}}/reject", response_model=ProposalOut)
async def reject_proposal(
    project_slug: str, env_name: str, proposal_id: uuid.UUID, ctx: EnvironmentRead,
    db: DbSession, meta: Meta, runtime: RuntimeDep,
) -> ProposalOut:  # fmt: skip
    return await _decide(False, project_slug, env_name, proposal_id, ctx, db, meta, runtime)
