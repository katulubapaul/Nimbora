"""The environment assistant (API side): conversations, questions, and deciding proposals.

The worker answers questions (``activities.AssistantActivities.answer``). Approving a proposal
runs the change through the same service code a person uses in the UI, as the approver.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from nimbora.core.config import Settings
from nimbora.core.db import utcnow
from nimbora.core.deps import RequestMeta, set_tenant
from nimbora.core.errors import (
    ConflictError,
    ForbiddenError,
    NimboraError,
    NotFoundError,
    RateLimitedError,
    ServiceUnavailableError,
)
from nimbora.core.temporal import TemporalConnection
from nimbora.modules.assistant.kinds import KIND_PERMISSION
from nimbora.modules.assistant.models import Conversation, Proposal, Turn
from nimbora.modules.assistant.schemas import (
    ConversationOut,
    ConversationsOut,
    ConversationSummary,
    ProposalOut,
    ProposalsOut,
    ToolCallOut,
    TurnOut,
)
from nimbora.modules.assistant.service import model_name
from nimbora.modules.assistant.workflow_types import TurnRef
from nimbora.modules.audit import service as audit
from nimbora.modules.deployments import service as deployments
from nimbora.modules.infra import service as infra
from nimbora.modules.infra.schemas import PostgresPlanIn
from nimbora.modules.orgs import service as orgs
from nimbora.modules.orgs.schemas import OrgContext
from nimbora.modules.projects import service as projects
from nimbora.modules.variables import service as variables
from nimbora.modules.variables.schemas import VariableIn

MAX_CONVERSATIONS_LISTED = 50


async def _env(db: AsyncSession, ctx: OrgContext, project_slug: str, env_name: str):  # type: ignore[no-untyped-def]
    project = await projects.get_project(db, ctx, project_slug)
    return project, await projects.get_environment_row(db, ctx, project, env_name)


def _turn_out(t: Turn) -> TurnOut:
    calls = [ToolCallOut.model_validate(c) for c in t.tool_calls or []]
    return TurnOut(
        id=t.id, question=t.question, status=t.status, answer=t.answer,  # type: ignore[arg-type]
        tool_calls=calls, provider=t.provider, model=t.model, input_chars=t.input_chars,
        redactions=t.redactions, error=t.error, requested_by_user_id=t.requested_by_user_id,
        created_at=t.created_at, finished_at=t.finished_at,
    )  # fmt: skip


def _proposal_out(p: Proposal) -> ProposalOut:
    status = "expired" if p.status == "open" and p.expires_at <= utcnow() else p.status
    return ProposalOut(
        id=p.id, conversation_id=p.conversation_id, turn_id=p.turn_id,
        kind=p.kind,  # type: ignore[arg-type]
        payload=p.payload, reason=p.reason, status=status,  # type: ignore[arg-type]
        permission=KIND_PERMISSION[p.kind].value, result=p.result or {}, error=p.error,
        proposed_for_user_id=p.proposed_for_user_id, decided_by_user_id=p.decided_by_user_id,
        decided_at=p.decided_at, expires_at=p.expires_at, created_at=p.created_at,
    )  # fmt: skip


def _summary(c: Conversation) -> ConversationSummary:
    return ConversationSummary(
        id=c.id, title=c.title, created_by_user_id=c.created_by_user_id, created_at=c.created_at,
        updated_at=c.updated_at,
    )  # fmt: skip


async def list_conversations(
    db: AsyncSession, ctx: OrgContext, *, project_slug: str, env_name: str
) -> ConversationsOut:
    _, env = await _env(db, ctx, project_slug, env_name)
    rows = (
        await db.execute(
            select(Conversation)
            .where(Conversation.org_id == ctx.org_id, Conversation.environment_id == env.id)
            .order_by(Conversation.updated_at.desc())
            .limit(MAX_CONVERSATIONS_LISTED)
        )
    ).scalars()
    return ConversationsOut(conversations=[_summary(c) for c in rows])


async def _conversation(
    db: AsyncSession, ctx: OrgContext, env_id: uuid.UUID, conversation_id: uuid.UUID
) -> Conversation:
    conv = (
        await db.execute(
            select(Conversation).where(
                Conversation.org_id == ctx.org_id,
                Conversation.environment_id == env_id,
                Conversation.id == conversation_id,
            )
        )
    ).scalar_one_or_none()
    if conv is None:
        raise NotFoundError("Conversation not found.")
    return conv


async def _conversation_out(db: AsyncSession, conv: Conversation) -> ConversationOut:
    turns = (
        await db.execute(
            select(Turn).where(Turn.conversation_id == conv.id).order_by(Turn.created_at)
        )
    ).scalars()
    proposals = (
        await db.execute(
            select(Proposal)
            .where(Proposal.conversation_id == conv.id)
            .order_by(Proposal.created_at)
        )
    ).scalars()
    return ConversationOut(
        **_summary(conv).model_dump(),
        turns=[_turn_out(t) for t in turns],
        proposals=[_proposal_out(p) for p in proposals],
    )


async def get_conversation(
    db: AsyncSession, ctx: OrgContext, *, project_slug: str, env_name: str,
    conversation_id: uuid.UUID,
) -> ConversationOut:  # fmt: skip
    _, env = await _env(db, ctx, project_slug, env_name)
    return await _conversation_out(db, await _conversation(db, ctx, env.id, conversation_id))


async def _ask(
    db: AsyncSession, ctx: OrgContext, conv: Conversation, question: str, *,
    settings: Settings, meta: RequestMeta, temporal: TemporalConnection,
) -> Turn:  # fmt: skip
    """Queue one turn (the caller commits, then starts the workflow)."""
    await orgs.lock_org(db, ctx.org_id)
    recent = (
        await db.execute(
            select(func.count()).select_from(Turn).where(
                Turn.org_id == ctx.org_id, Turn.created_at > utcnow() - timedelta(hours=1)
            )
        )
    ).scalar_one()  # fmt: skip
    if recent >= settings.ai_assistant_turns_per_hour:
        raise RateLimitedError(retry_after=600)
    busy = (
        await db.execute(
            select(func.count()).select_from(Turn).where(
                Turn.conversation_id == conv.id, Turn.status.in_(("queued", "running"))
            )
        )
    ).scalar_one()  # fmt: skip
    if busy:
        raise ConflictError("The assistant is still answering the last question.")
    turn = Turn(
        org_id=ctx.org_id, conversation_id=conv.id, question=question, status="queued",
        tool_calls=[], permissions=sorted(p.value for p in ctx.permissions),
        input_chars=0, redactions=0, requested_by_user_id=ctx.principal.user_id,
    )  # fmt: skip
    db.add(turn)
    conv.updated_at = utcnow()
    await db.flush()
    audit.record(
        db, meta=meta, actor=ctx.principal.actor(), action="ai.ask", org_id=ctx.org_id,
        target_type="ai_conversation", target_id=conv.id,
        metadata={"provider": settings.ai_provider, "model": model_name(settings),
                  "turn": str(turn.id)},
    )  # fmt: skip
    return turn


async def _ready(db: AsyncSession, ctx: OrgContext, settings: Settings) -> None:
    problem = settings.ai_configured
    if problem:
        raise ServiceUnavailableError(problem)
    if not await orgs.ai_enabled(db, ctx.org_id):
        raise ConflictError("An admin has not turned on AI for this organization (Settings).")


async def _start(temporal: TemporalConnection, org_id: uuid.UUID, turn_id: uuid.UUID) -> None:
    client = await temporal.client()
    try:
        await client.start_workflow(
            "AssistantTurn", TurnRef(str(org_id), str(turn_id)), id=f"assistant-{turn_id}",
            task_queue=temporal.task_queue,
        )  # fmt: skip
    except Exception as exc:
        raise ServiceUnavailableError("The workflow service is unavailable. Try again.") from exc


async def start_conversation(
    db: AsyncSession, ctx: OrgContext, *, project_slug: str, env_name: str, question: str,
    settings: Settings, meta: RequestMeta, temporal: TemporalConnection,
) -> ConversationOut:  # fmt: skip
    await _ready(db, ctx, settings)
    project, env = await _env(db, ctx, project_slug, env_name)
    await temporal.client()  # fail early if workflows are down
    title = " ".join(question.split())
    conv = Conversation(
        org_id=ctx.org_id, project_id=project.id, environment_id=env.id,
        title=title[:77] + "..." if len(title) > 80 else title,
        created_by_user_id=ctx.principal.user_id,
    )  # fmt: skip
    db.add(conv)
    await db.flush()
    turn = await _ask(db, ctx, conv, question, settings=settings, meta=meta, temporal=temporal)
    out = await _conversation_out(db, conv)
    await db.commit()
    await _start(temporal, ctx.org_id, turn.id)
    return out


async def ask(
    db: AsyncSession, ctx: OrgContext, *, project_slug: str, env_name: str,
    conversation_id: uuid.UUID, question: str, settings: Settings, meta: RequestMeta,
    temporal: TemporalConnection,
) -> TurnOut:  # fmt: skip
    await _ready(db, ctx, settings)
    _, env = await _env(db, ctx, project_slug, env_name)
    conv = await _conversation(db, ctx, env.id, conversation_id)
    await temporal.client()
    turn = await _ask(db, ctx, conv, question, settings=settings, meta=meta, temporal=temporal)
    out = _turn_out(turn)
    await db.commit()
    await _start(temporal, ctx.org_id, turn.id)
    return out


async def delete_conversation(
    db: AsyncSession, ctx: OrgContext, *, project_slug: str, env_name: str,
    conversation_id: uuid.UUID, meta: RequestMeta,
) -> None:  # fmt: skip
    _, env = await _env(db, ctx, project_slug, env_name)
    conv = await _conversation(db, ctx, env.id, conversation_id)
    busy = (
        await db.execute(
            select(func.count()).select_from(Turn).where(
                Turn.conversation_id == conv.id, Turn.status.in_(("queued", "running"))
            )
        )
    ).scalar_one()  # fmt: skip
    if busy:
        raise ConflictError("Wait until the assistant has answered, then delete.")
    await db.delete(conv)
    audit.record(
        db, meta=meta, actor=ctx.principal.actor(), action="ai.conversation.delete",
        org_id=ctx.org_id, target_type="ai_conversation", target_id=conv.id,
    )  # fmt: skip
    await db.commit()


async def list_proposals(
    db: AsyncSession, ctx: OrgContext, *, project_slug: str, env_name: str, only_open: bool
) -> ProposalsOut:
    _, env = await _env(db, ctx, project_slug, env_name)
    stmt = select(Proposal).where(Proposal.org_id == ctx.org_id, Proposal.environment_id == env.id)
    if only_open:
        stmt = stmt.where(Proposal.status == "open", Proposal.expires_at > utcnow())
    rows = (await db.execute(stmt.order_by(Proposal.created_at.desc()).limit(50))).scalars()
    return ProposalsOut(proposals=[_proposal_out(p) for p in rows])


async def _apply(
    db: AsyncSession, ctx: OrgContext, p: Proposal, *, project_slug: str, env_name: str,
    settings: Settings, meta: RequestMeta, temporal: TemporalConnection,
) -> dict[str, str]:  # fmt: skip
    """Run the change as the approver, through the normal service (which commits)."""
    payload = p.payload
    if p.kind == "set_variable":
        name = str(payload["name"])
        current = await variables.current(db, ctx.org_id, p.environment_id, name)
        if current is not None and current[0]:  # a person made it a secret meanwhile
            raise ConflictError(f"{name} is now a secret; the proposal would overwrite it.")
        await variables.set_variable(
            db, ctx, project_slug=project_slug, env_name=env_name, name=name,
            body=VariableIn(value=str(payload["value"]), secret=False), settings=settings,
            meta=meta,
        )  # fmt: skip
        return {}
    if p.kind == "delete_variable":
        await variables.delete_variable(
            db, ctx, project_slug=project_slug, env_name=env_name, name=str(payload["name"]),
            meta=meta,
        )  # fmt: skip
        return {}
    if p.kind == "rollback":
        d = await deployments.request_deployment(
            db, ctx, project_slug=project_slug, env_name=env_name, build_id=None,
            release_id=uuid.UUID(str(payload["release_id"])), settings=settings,
            temporal=temporal, meta=meta,
        )  # fmt: skip
        return {"deployment_id": str(d.id), "deployment_status": d.status}
    plan = await infra.request_postgres_plan(
        db, ctx,
        PostgresPlanIn(
            project=project_slug, environment=env_name,
            instance_class=payload["instance_class"], storage_gb=int(payload["storage_gb"]),
            engine_version=payload["engine_version"],
        ),
        meta=meta, temporal=temporal,
    )  # fmt: skip
    return {"plan_id": str(plan.id)}


async def decide(
    db: AsyncSession, ctx: OrgContext, *, project_slug: str, env_name: str,
    proposal_id: uuid.UUID, approve: bool, settings: Settings, meta: RequestMeta,
    temporal: TemporalConnection,
) -> ProposalOut:  # fmt: skip
    if not ctx.principal.is_session:
        raise ForbiddenError("Deciding on an AI proposal needs a signed-in person, not a token.")
    _, env = await _env(db, ctx, project_slug, env_name)
    p = (
        await db.execute(
            select(Proposal)
            .where(Proposal.org_id == ctx.org_id, Proposal.environment_id == env.id,
                   Proposal.id == proposal_id)
            .with_for_update()
        )
    ).scalar_one_or_none()  # fmt: skip
    if p is None:
        raise NotFoundError("Proposal not found.")
    needed = KIND_PERMISSION[p.kind]
    if not ctx.can(needed):
        raise ForbiddenError(f"This proposal needs the '{needed.value}' permission.")
    if p.status != "open":
        raise ConflictError(f"This proposal was already {p.status}.")
    if p.expires_at <= utcnow():
        raise ConflictError("This proposal has expired. Ask the assistant again.")
    org_id, pid, kind = ctx.org_id, p.id, p.kind
    p.status = "approved" if approve else "rejected"
    p.decided_by_user_id, p.decided_at, p.error = ctx.principal.user_id, utcnow(), None
    if not approve:
        audit.record(
            db, meta=meta, actor=ctx.principal.actor(), action="ai.proposal.reject",
            org_id=org_id, target_type="ai_proposal", target_id=pid, metadata={"kind": kind},
        )  # fmt: skip
        out = _proposal_out(p)
        await db.commit()
        return out
    audit.record(
        db, meta=meta, actor=ctx.principal.actor(), action="ai.proposal.approve", org_id=org_id,
        target_type="ai_proposal", target_id=pid, metadata={"kind": kind},
    )  # fmt: skip
    await db.flush()
    # The change and the decision commit together (the service commits its own transaction).
    try:
        result = await _apply(
            db, ctx, p, project_slug=project_slug, env_name=env_name, settings=settings,
            meta=meta, temporal=temporal,
        )  # fmt: skip
    except NimboraError as exc:
        await db.rollback()
        await set_tenant(db, org_id)
        row = await db.get(Proposal, pid)
        if row is not None:
            row.error = str(exc)[:500]
            if row.status == "open":  # the change did not happen: it stays open
                audit.record(
                    db, meta=meta, actor=ctx.principal.actor(), action="ai.proposal.approve",
                    org_id=org_id, target_type="ai_proposal", target_id=pid, outcome="failure",
                    metadata={"kind": kind, "error": type(exc).__name__},
                )  # fmt: skip
        await db.commit()
        raise
    await set_tenant(db, org_id)
    row = await db.get(Proposal, pid)
    if row is None:  # deleted in between; the change is done
        raise NotFoundError("Proposal not found.")
    row.result = result
    out = _proposal_out(row)
    await db.commit()
    return out
