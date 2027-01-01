"""Alert activities (worker side): evaluate rules, record transitions, deliver notifications."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from temporalio import activity
from temporalio.exceptions import ApplicationError

from nimbora.core import crypto
from nimbora.core.db import utcnow
from nimbora.core.deps import set_tenant
from nimbora.core.errors import NimboraError
from nimbora.core.logging import get_logger
from nimbora.core.runtime import Runtime
from nimbora.modules.alerts import delivery, service
from nimbora.modules.alerts import rules as alert_rules
from nimbora.modules.alerts.models import AlertEvent, AlertRule, NotificationChannel
from nimbora.modules.alerts.workflow_types import (
    ACT_CHECK,
    ACT_DELIVER,
    ACT_TARGETS,
    ACT_TEST,
    ChannelRef,
    EnvironmentRef,
    EventRef,
    TestOutcome,
)
from nimbora.modules.costs import service as costs
from nimbora.modules.deployments import service as deployments
from nimbora.modules.deployments.agent_client import AgentClient, AgentError
from nimbora.modules.infra import service as infra
from nimbora.modules.orgs import service as orgs
from nimbora.modules.projects import service as projects
from nimbora.modules.providers.aws import cloudwatch, sts
from nimbora.modules.scans import service as scans
from nimbora.modules.variables import service as keys

_log = get_logger("nimbora.alerts")
EVENT_RETENTION = timedelta(days=90)


class _UnmeasuredError(Exception):
    """This check could not measure anything (the message goes on the rules)."""


class AlertActivities:
    def __init__(self, runtime: Runtime) -> None:
        self.runtime = runtime

    # --- measuring --------------------------------------------------------------------------

    async def _local(
        self, org: uuid.UUID, env: uuid.UUID, container: str | None, metrics: set[str]
    ) -> dict[str, float | None]:
        if container is None:
            return dict.fromkeys(metrics, None) | ({"down": 1.0} if "down" in metrics else {})
        try:
            async with AgentClient(self.runtime.settings) as agent:
                usage = await agent.stats(org_id=org, environment_id=env, container=container)
        except AgentError as exc:
            if exc.retryable:
                raise _UnmeasuredError(str(exc)) from exc
            usage = None  # the agent no longer knows the container: it is gone
        settings = self.runtime.settings
        values: dict[str, float | None] = {"down": 0.0 if usage else 1.0}
        cpu = usage.get("cpu_percent") if usage else None
        # Docker reports 100 % per core; rules use the share of the app's CPU allowance.
        values["cpu"] = float(cpu) / settings.app_cpus if isinstance(cpu, int | float) else None
        mem, limit = (
            (usage.get("memory_bytes"), usage.get("memory_limit_bytes")) if usage else (None, None)
        )
        values["memory"] = (
            float(mem) / float(limit) * 100
            if isinstance(mem, int | float) and isinstance(limit, int | float) and limit
            else None
        )
        return {m: values.get(m) for m in metrics}

    async def _aws(
        self, target: infra.ObservedTarget, rules: list[AlertRule]
    ) -> dict[uuid.UUID, float | None]:
        if not target.connection.metrics_ready:
            raise _UnmeasuredError(
                "The AWS connection's role predates metrics. Update the CloudFormation stack with "
                "the current template (5c-1 or later), then verify the connection again."
            )
        conn = target.connection
        try:
            creds = await asyncio.to_thread(
                sts.assume, self.runtime.settings, role_arn=conn.role_arn,
                external_id=conn.external_id,
                session_name=f"nimbora-alerts-{uuid.uuid4().hex[:12]}",
            )  # fmt: skip
        except (sts.VerificationError, sts.TransientError) as exc:
            raise _UnmeasuredError(str(exc)) from exc
        cw = sts.client(self.runtime.settings, "cloudwatch", target.region, creds)
        now = datetime.now(UTC)
        out: dict[uuid.UUID, float | None] = {}
        for rule in rules:
            spec = cloudwatch.alert_spec(
                rule.metric, kind=target.kind, cluster_arn=target.cluster_arn or "",
                service=target.service_name or "", load_balancer_arn=target.load_balancer_arn or "",
                target_group_arn=target.target_group_arn or "",
                distribution_id=target.distribution_id or "",
            )  # fmt: skip
            if spec is None:
                out[rule.id] = None
                continue
            try:
                value = await asyncio.to_thread(
                    cloudwatch.read_value, cw, spec, end=now, minutes=rule.duration_minutes
                )
            except cloudwatch.CloudWatchError as exc:
                raise _UnmeasuredError(str(exc)) from exc
            if rule.metric == "errors_5xx" and target.kind == "service" and value is None:
                value = 0.0  # the load balancer publishes 5xx counts only when there are some
            if rule.metric == "down" and value is not None:
                value = 1.0 if value < 1 else 0.0
            out[rule.id] = value
        return out

    async def _critical(self, db: AsyncSession, org: uuid.UUID, env: uuid.UUID) -> float | None:
        """Critical findings in the live release's latest finished scan, or None."""
        build_id = await deployments.live_build_id(db, org, env)
        if build_id is None:
            return None
        scan = await scans.latest(db, org, build_id=build_id)
        if scan is None or scan.status != "succeeded":
            return None
        return float(scan.critical)

    # --- activities -------------------------------------------------------------------------

    @activity.defn(name=ACT_TARGETS)
    async def targets(self) -> list[EnvironmentRef]:
        """Environments with enabled rules, organization by organization (RLS). Also drops
        events older than the retention period."""
        refs: list[EnvironmentRef] = []
        cutoff = utcnow() - EVENT_RETENTION
        async with self.runtime.db.sessionmaker() as db:
            for org_id in await orgs.all_org_ids(db):
                await set_tenant(db, org_id)
                await db.execute(
                    delete(AlertEvent).where(
                        AlertEvent.org_id == org_id, AlertEvent.created_at < cutoff
                    )
                )
                envs = (
                    await db.execute(
                        select(AlertRule.environment_id)
                        .where(AlertRule.org_id == org_id, AlertRule.enabled.is_(True))
                        .distinct()
                    )
                ).scalars()
                refs += [EnvironmentRef(str(org_id), str(e)) for e in envs]
                await db.commit()
        return refs

    @activity.defn(name=ACT_CHECK)
    async def check_environment(self, ref: EnvironmentRef) -> list[str]:
        """Measure, update each rule's state, and return the IDs of new events."""
        org, env = uuid.UUID(ref.org_id), uuid.UUID(ref.environment_id)
        async with self.runtime.db.sessionmaker() as db:
            await set_tenant(db, org)
            rules = list(
                (
                    await db.execute(
                        select(AlertRule)
                        .where(
                            AlertRule.org_id == org,
                            AlertRule.environment_id == env,
                            AlertRule.enabled.is_(True),
                        )
                        .with_for_update(skip_locked=True)
                    )
                ).scalars()
            )
            if not rules:
                await db.commit()
                return []
            kind = await service.target_kind(db, org, env)
            deployed = await deployments.has_live_release(db, org, env)
            container = await deployments.live_container(db, org, env) if kind == "local" else None
            problem: str | None = None
            target: infra.ObservedTarget | None = None
            try:
                target = await infra.observed_target(db, org, env) if kind != "local" else None
            except NimboraError as exc:
                problem = str(exc)
            now = utcnow()
            measurable = [r for r in rules if r.metric in alert_rules.SUPPORTED[kind]]
            for r in rules:
                r.last_checked_at = now
                if r not in measurable:
                    r.last_error = "This environment cannot measure this metric any more."
            if not deployed:
                problem = "Nothing is deployed yet."  # cost rules are checked anyway
            values: dict[uuid.UUID, float | None] = {}
            problems: dict[uuid.UUID, str] = {}
            # Cost and vulnerabilities come from Nimbora's own records (Phase 5f).
            recorded = [r for r in measurable if r.metric in alert_rules.RECORDED]
            probed = [r for r in measurable if r.metric not in alert_rules.RECORDED]
            for r in recorded:
                if r.metric == "cost":
                    values[r.id] = await costs.month_to_date(db, org, env)
                elif not deployed:
                    problems[r.id] = "Nothing is deployed yet."
                else:
                    values[r.id] = await self._critical(db, org, env)
            if problem is None and probed:
                try:
                    if kind == "local":
                        by_metric = await self._local(
                            org, env, container, {r.metric for r in probed}
                        )
                        values |= {r.id: by_metric.get(r.metric) for r in probed}
                    elif target is not None:
                        values |= await self._aws(target, probed)
                except _UnmeasuredError as exc:
                    problem = str(exc)
            for r in probed:
                if problem is not None:
                    problems[r.id] = problem
            slack = timedelta(seconds=self.runtime.settings.alert_check_interval_minutes * 30)
            names = await projects.environment_names(db, org, env)
            where = "/".join(names) if names else "an environment"
            created: list[str] = []
            for r in measurable:
                if r.id in problems:
                    r.last_error = problems[r.id][:500]
                    continue
                value = values.get(r.id)
                r.last_value, r.last_error = value, None
                decision = alert_rules.decide(
                    metric=r.metric, value=value, threshold=r.threshold,
                    minutes=r.duration_minutes, state=r.state, breach_since=r.breach_since,
                    now=now, aggregated=kind != "local" or r.metric in alert_rules.RECORDED,
                    slack=slack,
                )  # fmt: skip
                r.state, r.breach_since = decision.state, decision.breach_since
                if decision.transition is None:
                    continue
                what = alert_rules.describe(r.metric, r.threshold, r.duration_minutes, kind)
                shown = "" if value is None or r.metric == "down" else f" (now {value:g})"
                if r.metric == "cost" and value is not None:
                    shown = f" (now {value:.2f})"
                verb = "Firing" if decision.transition == "firing" else "Resolved"
                event = AlertEvent(
                    org_id=org, environment_id=env, rule_id=r.id, rule_name=r.name,
                    state=decision.transition, value=value,
                    message=f"{verb}: {r.name} on {where}: {what}{shown}."[:500], deliveries=[],
                )  # fmt: skip
                db.add(event)
                await db.flush()
                created.append(str(event.id))
            await db.commit()
        return created

    async def _webhook_secrets(
        self, db: AsyncSession, ch: NotificationChannel
    ) -> tuple[str, bytes]:
        kek = keys.kek(self.runtime.settings)
        if kek is None or not ch.webhook_ciphertext or not ch.secret_ciphertext:
            raise delivery.DeliveryError("NIMBORA_SECRETS_KEY is not set on the worker.")
        try:
            data_key = await keys.data_key(db, ch.org_id, kek, create=False)
            url = crypto.open_(
                data_key, ch.webhook_ciphertext,
                service.associated_data(ch.org_id, ch.id, "url"),
            ).decode()  # fmt: skip
            secret = crypto.open_(
                data_key, ch.secret_ciphertext,
                service.associated_data(ch.org_id, ch.id, "secret"),
            )  # fmt: skip
        except crypto.CryptoError as exc:
            raise delivery.DeliveryError(f"The webhook could not be decrypted: {exc}") from exc
        return url, secret

    async def _send(
        self, db: AsyncSession, ch: NotificationChannel, *, subject: str, text: str,
        event: dict[str, Any],
    ) -> None:  # fmt: skip
        settings = self.runtime.settings
        if ch.kind == "email":
            contacts = await orgs.member_contacts(
                db, ch.org_id, (uuid.UUID(u) for u in ch.recipients)
            )
            await delivery.send_email(
                settings, to=sorted(e for e, _ in contacts.values()), subject=subject, text=text
            )
        else:
            url, secret = await self._webhook_secrets(db, ch)
            await delivery.send_webhook(
                settings, url=url, secret=secret, payload={"text": text, "event": event}
            )

    def _link(self, org_slug: str, names: tuple[str, str] | None) -> str:
        base = self.runtime.settings.public_web_url
        if not base or not names:
            return ""
        return f"{base}/orgs/{org_slug}/projects/{names[0]}/environments/{names[1]}"

    @activity.defn(name=ACT_DELIVER)
    async def deliver(self, ref: EventRef) -> None:
        org = uuid.UUID(ref.org_id)
        async with self.runtime.db.sessionmaker() as db:
            await set_tenant(db, org)
            event = (
                await db.execute(
                    select(AlertEvent)
                    .where(AlertEvent.org_id == org, AlertEvent.id == uuid.UUID(ref.event_id))
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if event is None:
                await db.commit()
                return
            rule = await db.get(AlertRule, event.rule_id) if event.rule_id else None
            channel_ids = list(rule.channel_ids) if rule else []
            done = {d["channel_id"] for d in event.deliveries if d.get("ok")}
            names = await projects.environment_names(db, org, event.environment_id)
            org_slug = await orgs.org_slug_by_id(db, org) or ""
            link = self._link(org_slug, names)
            text = event.message + (f"\n{link}" if link else "")
            subject = f"[Nimbora] {event.state.upper()}: {event.rule_name}" + (
                f" ({'/'.join(names)})" if names else ""
            )
            payload = {
                "id": str(event.id), "state": event.state, "rule": event.rule_name,
                "metric": rule.metric if rule else None,
                "threshold": rule.threshold if rule else None, "value": event.value,
                "organization": org_slug, "project": names[0] if names else None,
                "environment": names[1] if names else None, "url": link or None,
                "at": event.created_at.isoformat(),
            }  # fmt: skip
            results = [d for d in event.deliveries if d.get("ok")]
            failed = False
            for cid in channel_ids:
                if cid in done:
                    continue
                ch = await db.get(NotificationChannel, uuid.UUID(cid))
                if ch is None or ch.org_id != org or not ch.enabled:
                    continue
                error = None
                try:
                    await self._send(db, ch, subject=subject, text=text, event=payload)
                    ch.last_sent_at, ch.last_error = utcnow(), None
                except delivery.DeliveryError as exc:
                    error, failed = str(exc)[:500], True
                    ch.last_error = error
                results.append(
                    {
                        "channel_id": cid,
                        "ok": error is None,
                        "error": error,
                        "at": utcnow().isoformat(),
                    }
                )
            event.deliveries = results
            await db.commit()
        if failed:  # Temporal retries; channels that succeeded are skipped next time
            raise ApplicationError("Some notifications failed.", type="DeliveryFailed")

    @activity.defn(name=ACT_TEST)
    async def test_channel(self, ref: ChannelRef) -> TestOutcome:
        org = uuid.UUID(ref.org_id)
        async with self.runtime.db.sessionmaker() as db:
            await set_tenant(db, org)
            ch = (
                await db.execute(
                    select(NotificationChannel).where(
                        NotificationChannel.org_id == org,
                        NotificationChannel.id == uuid.UUID(ref.channel_id),
                    )
                )
            ).scalar_one_or_none()
            if ch is None:
                await db.commit()
                return TestOutcome(False, "The channel no longer exists.")
            text = f"Test notification from Nimbora for the channel “{ch.name}”. No action needed."
            try:
                await self._send(
                    db, ch, subject="[Nimbora] Test notification", text=text,
                    event={"id": None, "state": "test", "rule": None, "at": utcnow().isoformat()},
                )  # fmt: skip
            except delivery.DeliveryError as exc:
                ch.last_error = str(exc)[:500]
                await db.commit()
                return TestOutcome(False, str(exc))
            ch.last_sent_at, ch.last_error = utcnow(), None
            await db.commit()
            return TestOutcome(True, None)

    def all(self) -> list[object]:
        return [self.targets, self.check_environment, self.deliver, self.test_channel]
