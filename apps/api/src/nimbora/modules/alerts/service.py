"""Alert rules and notification channels (API side). The worker evaluates and delivers."""

from __future__ import annotations

import secrets as stdlib_secrets
import uuid
from datetime import timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from nimbora.core import crypto
from nimbora.core.config import Settings
from nimbora.core.deps import RequestMeta
from nimbora.core.errors import ConflictError, NimboraError, NotFoundError, ServiceUnavailableError
from nimbora.core.temporal import TemporalConnection
from nimbora.modules.alerts import rules as alert_rules
from nimbora.modules.alerts.delivery_rules import check_webhook_url
from nimbora.modules.alerts.models import AlertEvent, AlertRule, NotificationChannel
from nimbora.modules.alerts.schemas import (
    AlertsOut,
    ChannelCreated,
    ChannelIn,
    ChannelOut,
    ChannelsOut,
    ChannelUpdate,
    EmailChannelIn,
    EventOut,
    Recipient,
    RuleIn,
    RuleOut,
    RuleUpdate,
    TestResult,
)
from nimbora.modules.alerts.workflow_types import ChannelRef, TestOutcome
from nimbora.modules.audit import service as audit
from nimbora.modules.infra import service as infra
from nimbora.modules.orgs import service as orgs
from nimbora.modules.orgs.schemas import OrgContext
from nimbora.modules.projects import service as projects
from nimbora.modules.variables import service as keys

MAX_CHANNELS = 50
_NO_KEY = (
    "Webhook channels need NIMBORA_SECRETS_KEY (their URLs are stored encrypted). Ask the "
    "instance operator to set it, or use an email channel."
)


class InvalidChannelError(NimboraError):
    status_code = 422
    code = "invalid-channel"
    title = "Invalid notification channel"


def associated_data(org_id: uuid.UUID, channel_id: uuid.UUID, field: str) -> bytes:
    return f"nimbora-channel:{org_id}:{channel_id}:{field}".encode()


# --- channels ---------------------------------------------------------------------------------


async def _channel_out(db: AsyncSession, ch: NotificationChannel) -> ChannelOut:
    contacts = await orgs.member_contacts(db, ch.org_id, (uuid.UUID(u) for u in ch.recipients))
    return ChannelOut(
        id=ch.id, name=ch.name, kind=ch.kind, enabled=ch.enabled,  # type: ignore[arg-type]
        recipients=[
            Recipient(user_id=uid, email=email, display_name=name)
            for uid, (email, name) in sorted(contacts.items(), key=lambda kv: kv[1][0])
        ],
        webhook_host=ch.webhook_host, last_sent_at=ch.last_sent_at, last_error=ch.last_error,
        created_at=ch.created_at,
    )  # fmt: skip


async def _members_only(db: AsyncSession, ctx: OrgContext, user_ids: list[uuid.UUID]) -> list[str]:
    found = await orgs.member_contacts(db, ctx.org_id, user_ids)
    missing = set(user_ids) - set(found)
    if missing:
        raise InvalidChannelError("Recipients must be members of this organization.")
    return sorted(str(u) for u in found)


async def _seal_webhook(
    db: AsyncSession, ctx: OrgContext, ch: NotificationChannel, url: str, settings: Settings,
    *, new_secret: bool,
) -> str | None:  # fmt: skip
    try:
        _, host, _ = check_webhook_url(url, allow_private=settings.webhook_allow_private_networks)
    except ValueError as exc:
        raise InvalidChannelError(str(exc)) from exc
    kek = keys.kek(settings)
    if kek is None:
        raise ServiceUnavailableError(_NO_KEY)
    try:
        data_key = await keys.data_key(db, ctx.org_id, kek, create=True)
    except crypto.CryptoError as exc:
        raise ServiceUnavailableError(str(exc)) from exc
    ch.webhook_host = host
    ch.webhook_ciphertext = crypto.seal(
        data_key, url.encode(), associated_data(ctx.org_id, ch.id, "url")
    )
    if not new_secret:
        return None
    secret = "nbs_" + stdlib_secrets.token_urlsafe(32)
    ch.secret_ciphertext = crypto.seal(
        data_key, secret.encode(), associated_data(ctx.org_id, ch.id, "secret")
    )
    return secret


async def list_channels(db: AsyncSession, ctx: OrgContext, settings: Settings) -> ChannelsOut:
    rows = (
        await db.execute(
            select(NotificationChannel)
            .where(NotificationChannel.org_id == ctx.org_id)
            .order_by(NotificationChannel.name)
        )
    ).scalars()
    return ChannelsOut(
        channels=[await _channel_out(db, ch) for ch in rows],
        email_enabled=settings.email_enabled, webhooks_enabled=settings.secrets_key is not None,
    )  # fmt: skip


async def _get_channel(
    db: AsyncSession, ctx: OrgContext, channel_id: uuid.UUID
) -> NotificationChannel:
    ch = (
        await db.execute(
            select(NotificationChannel).where(
                NotificationChannel.org_id == ctx.org_id, NotificationChannel.id == channel_id
            )
        )
    ).scalar_one_or_none()
    if ch is None:
        raise NotFoundError("Notification channel not found.")
    return ch


async def create_channel(
    db: AsyncSession, ctx: OrgContext, body: ChannelIn, *, settings: Settings, meta: RequestMeta
) -> ChannelCreated:
    count = (
        await db.execute(
            select(func.count())
            .select_from(NotificationChannel)
            .where(NotificationChannel.org_id == ctx.org_id)
        )
    ).scalar_one()
    if count >= MAX_CHANNELS:
        raise ConflictError(f"An organization can have at most {MAX_CHANNELS} channels.")
    ch = NotificationChannel(
        id=uuid.uuid4(), org_id=ctx.org_id, name=body.name, kind=body.kind, recipients=[],
        enabled=True, created_by_user_id=ctx.principal.user_id,
    )  # fmt: skip
    secret = None
    if isinstance(body, EmailChannelIn):
        if not settings.email_enabled:
            raise ServiceUnavailableError(
                "Email is not configured on this instance (NIMBORA_SMTP_HOST, NIMBORA_SMTP_FROM)."
            )
        ch.recipients = await _members_only(db, ctx, body.recipients)
    else:
        secret = await _seal_webhook(db, ctx, ch, body.url, settings, new_secret=True)
    db.add(ch)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise ConflictError("A channel with this name already exists.") from exc
    audit.record(
        db, meta=meta, actor=ctx.principal.actor(), action="alert_channel.create",
        org_id=ctx.org_id, target_type="notification_channel", target_id=ch.id,
        metadata={"name": ch.name, "kind": ch.kind, "host": ch.webhook_host},
    )  # fmt: skip
    out = ChannelCreated(channel=await _channel_out(db, ch), signing_secret=secret)
    await db.commit()
    return out


async def update_channel(
    db: AsyncSession, ctx: OrgContext, channel_id: uuid.UUID, body: ChannelUpdate, *,
    settings: Settings, meta: RequestMeta,
) -> ChannelOut:  # fmt: skip
    ch = await _get_channel(db, ctx, channel_id)
    if body.name is not None:
        ch.name = body.name
    if body.enabled is not None:
        ch.enabled = body.enabled
    if body.recipients is not None:
        if ch.kind != "email":
            raise InvalidChannelError("Only email channels have recipients.")
        ch.recipients = await _members_only(db, ctx, body.recipients)
    if body.url is not None:
        if ch.kind != "webhook":
            raise InvalidChannelError("Only webhook channels have a URL.")
        await _seal_webhook(db, ctx, ch, body.url, settings, new_secret=False)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise ConflictError("A channel with this name already exists.") from exc
    audit.record(
        db, meta=meta, actor=ctx.principal.actor(), action="alert_channel.update",
        org_id=ctx.org_id, target_type="notification_channel", target_id=ch.id,
        metadata={"fields": sorted(body.model_dump(exclude_none=True, exclude={"url"}))
                  + (["url"] if body.url is not None else [])},
    )  # fmt: skip
    out = await _channel_out(db, ch)
    await db.commit()
    return out


async def delete_channel(
    db: AsyncSession, ctx: OrgContext, channel_id: uuid.UUID, *, meta: RequestMeta
) -> None:
    ch = await _get_channel(db, ctx, channel_id)
    for rule in (
        await db.execute(select(AlertRule).where(AlertRule.org_id == ctx.org_id))
    ).scalars():
        if str(ch.id) in rule.channel_ids:
            rule.channel_ids = [c for c in rule.channel_ids if c != str(ch.id)]
    await db.delete(ch)
    audit.record(
        db, meta=meta, actor=ctx.principal.actor(), action="alert_channel.delete",
        org_id=ctx.org_id, target_type="notification_channel", target_id=channel_id,
        metadata={"name": ch.name},
    )  # fmt: skip
    await db.commit()


async def test_channel(
    db: AsyncSession, ctx: OrgContext, channel_id: uuid.UUID, *, temporal: TemporalConnection,
    meta: RequestMeta,
) -> TestResult:  # fmt: skip
    ch = await _get_channel(db, ctx, channel_id)
    audit.record(
        db, meta=meta, actor=ctx.principal.actor(), action="alert_channel.test",
        org_id=ctx.org_id, target_type="notification_channel", target_id=ch.id,
    )  # fmt: skip
    await db.commit()
    client = await temporal.client()
    try:
        outcome = await client.execute_workflow(
            "TestNotificationChannel", ChannelRef(str(ctx.org_id), str(channel_id)),
            id=f"alert-test-{channel_id}-{uuid.uuid4().hex[:8]}", task_queue=temporal.task_queue,
            result_type=TestOutcome, execution_timeout=timedelta(seconds=40),
        )  # fmt: skip
    except Exception as exc:  # timeouts and worker failures: the channel itself was not judged
        raise ServiceUnavailableError("The test could not run. Try again.") from exc
    return TestResult(ok=outcome.ok, error=outcome.error)


# --- rules --------------------------------------------------------------------------------------


async def _environment(db: AsyncSession, ctx: OrgContext, project_slug: str, env_name: str):  # type: ignore[no-untyped-def]
    project = await projects.get_project(db, ctx, project_slug)
    return project, await projects.get_environment_row(db, ctx, project, env_name)


async def target_kind(db: AsyncSession, org_id: uuid.UUID, environment_id: uuid.UUID) -> str:
    kind, _, _ = await infra.environment_target(db, org_id, environment_id)
    return {"aws": "service", "site": "site"}.get(kind, "local")


def _rule_out(rule: AlertRule, target: str) -> RuleOut:
    return RuleOut(
        id=rule.id, name=rule.name, metric=rule.metric, threshold=rule.threshold,  # type: ignore[arg-type]
        duration_minutes=rule.duration_minutes,
        channel_ids=[uuid.UUID(c) for c in rule.channel_ids], enabled=rule.enabled,
        state=rule.state,  # type: ignore[arg-type]
        description=alert_rules.describe(
            rule.metric, rule.threshold, rule.duration_minutes, target
        ),
        unit=alert_rules.unit(rule.metric, target), last_value=rule.last_value,
        last_checked_at=rule.last_checked_at, last_error=rule.last_error,
    )  # fmt: skip


def _event_out(e: AlertEvent) -> EventOut:
    return EventOut.model_validate(
        {
            "id": e.id,
            "rule_id": e.rule_id,
            "rule_name": e.rule_name,
            "state": e.state,
            "value": e.value,
            "message": e.message,
            "deliveries": e.deliveries,
            "created_at": e.created_at,
        }
    )


async def _channels_exist(db: AsyncSession, ctx: OrgContext, ids: list[uuid.UUID]) -> list[str]:
    if not ids:
        return []
    found = set(
        (
            await db.execute(
                select(NotificationChannel.id).where(
                    NotificationChannel.org_id == ctx.org_id, NotificationChannel.id.in_(ids)
                )
            )
        ).scalars()
    )
    if found != set(ids):
        raise ConflictError("Some of the chosen channels do not exist.")
    return [str(i) for i in dict.fromkeys(ids)]


async def list_alerts(
    db: AsyncSession, ctx: OrgContext, *, project_slug: str, env_name: str, settings: Settings
) -> AlertsOut:
    _, env = await _environment(db, ctx, project_slug, env_name)
    target = await target_kind(db, ctx.org_id, env.id)
    rows = (
        await db.execute(
            select(AlertRule)
            .where(AlertRule.org_id == ctx.org_id, AlertRule.environment_id == env.id)
            .order_by(AlertRule.created_at)
        )
    ).scalars()
    events = (
        await db.execute(
            select(AlertEvent)
            .where(AlertEvent.org_id == ctx.org_id, AlertEvent.environment_id == env.id)
            .order_by(AlertEvent.created_at.desc())
            .limit(50)
        )
    ).scalars()
    return AlertsOut(
        target=target,  # type: ignore[arg-type]
        metrics=list(alert_rules.SUPPORTED[target]),  # type: ignore[arg-type]
        rules=[_rule_out(r, target) for r in rows], events=[_event_out(e) for e in events],
        checks_enabled=settings.alert_check_interval_minutes > 0,
    )  # fmt: skip


async def create_rule(
    db: AsyncSession, ctx: OrgContext, *, project_slug: str, env_name: str, body: RuleIn,
    meta: RequestMeta,
) -> RuleOut:  # fmt: skip
    project, env = await _environment(db, ctx, project_slug, env_name)
    await projects.lock_environment(db, ctx, env.id)
    target = await target_kind(db, ctx.org_id, env.id)
    if body.metric not in alert_rules.SUPPORTED[target]:
        where = {"local": "local deployments", "service": "apps on ECS", "site": "static sites"}
        raise ConflictError(f"{body.metric} cannot be measured for {where[target]}.")
    count = (
        await db.execute(
            select(func.count())
            .select_from(AlertRule)
            .where(AlertRule.org_id == ctx.org_id, AlertRule.environment_id == env.id)
        )
    ).scalar_one()
    if count >= alert_rules.MAX_RULES_PER_ENVIRONMENT:
        raise ConflictError(
            f"An environment can have at most {alert_rules.MAX_RULES_PER_ENVIRONMENT} rules."
        )
    rule = AlertRule(
        org_id=ctx.org_id, project_id=project.id, environment_id=env.id, name=body.name,
        metric=body.metric, threshold=0 if body.metric == "down" else body.threshold,
        duration_minutes=body.duration_minutes,
        channel_ids=await _channels_exist(db, ctx, body.channel_ids), enabled=body.enabled,
        state="ok",
    )  # fmt: skip
    db.add(rule)
    await db.flush()
    audit.record(
        db, meta=meta, actor=ctx.principal.actor(), action="alert_rule.create", org_id=ctx.org_id,
        target_type="environment", target_id=env.id,
        metadata={"rule": str(rule.id), "metric": rule.metric, "threshold": rule.threshold,
                  "minutes": rule.duration_minutes},
    )  # fmt: skip
    out = _rule_out(rule, target)
    await db.commit()
    return out


async def _get_rule(
    db: AsyncSession, ctx: OrgContext, env_id: uuid.UUID, rule_id: uuid.UUID
) -> AlertRule:
    rule = (
        await db.execute(
            select(AlertRule).where(
                AlertRule.org_id == ctx.org_id,
                AlertRule.environment_id == env_id,
                AlertRule.id == rule_id,
            )
        )
    ).scalar_one_or_none()
    if rule is None:
        raise NotFoundError("Alert rule not found.")
    return rule


async def update_rule(
    db: AsyncSession, ctx: OrgContext, *, project_slug: str, env_name: str, rule_id: uuid.UUID,
    body: RuleUpdate, meta: RequestMeta,
) -> RuleOut:  # fmt: skip
    _, env = await _environment(db, ctx, project_slug, env_name)
    rule = await _get_rule(db, ctx, env.id, rule_id)
    if body.name is not None:
        rule.name = body.name
    if body.threshold is not None and rule.metric != "down":
        rule.threshold = body.threshold
    if body.duration_minutes is not None:
        rule.duration_minutes = body.duration_minutes
    if body.channel_ids is not None:
        rule.channel_ids = await _channels_exist(db, ctx, body.channel_ids)
    if body.enabled is not None:
        rule.enabled = body.enabled
        if not body.enabled:  # a disabled rule starts over when enabled again
            rule.state, rule.breach_since = "ok", None
    audit.record(
        db, meta=meta, actor=ctx.principal.actor(), action="alert_rule.update", org_id=ctx.org_id,
        target_type="environment", target_id=env.id,
        metadata={"rule": str(rule.id), **body.model_dump(exclude_none=True, mode="json")},
    )  # fmt: skip
    out = _rule_out(rule, await target_kind(db, ctx.org_id, env.id))
    await db.commit()
    return out


async def delete_rule(
    db: AsyncSession, ctx: OrgContext, *, project_slug: str, env_name: str, rule_id: uuid.UUID,
    meta: RequestMeta,
) -> None:  # fmt: skip
    _, env = await _environment(db, ctx, project_slug, env_name)
    rule = await _get_rule(db, ctx, env.id, rule_id)
    await db.execute(delete(AlertRule).where(AlertRule.id == rule.id))
    audit.record(
        db, meta=meta, actor=ctx.principal.actor(), action="alert_rule.delete", org_id=ctx.org_id,
        target_type="environment", target_id=env.id, metadata={"rule": str(rule.id)},
    )  # fmt: skip
    await db.commit()
