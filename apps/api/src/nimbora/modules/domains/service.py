"""Custom domains (API side). The worker talks to ACM; this module decides what it should do.

An environment's names (``domains``) are the desired set. Nimbora keeps one certificate per
environment covering that set; when the set grows it requests a new one, and certificates that
are superseded or no longer attached are deleted. A domain plan attaches the set to the
environment's load balancer rule or CloudFront distribution through the usual approval.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from nimbora.core import events
from nimbora.core.config import Settings
from nimbora.core.deps import RequestMeta
from nimbora.core.errors import (
    ConflictError,
    NimboraError,
    NotFoundError,
    ServiceUnavailableError,
)
from nimbora.core.logging import get_logger
from nimbora.core.temporal import TemporalConnection
from nimbora.modules.audit import service as audit
from nimbora.modules.domains import names
from nimbora.modules.domains.models import Certificate, Domain
from nimbora.modules.domains.schemas import (
    CertificateOut,
    DnsRecord,
    DomainOut,
    DomainPlanOut,
    DomainsOut,
    DomainStatus,
)
from nimbora.modules.domains.workflow_types import AttachRef, CertificateRef
from nimbora.modules.infra import service as infra
from nimbora.modules.orgs.schemas import OrgContext
from nimbora.modules.projects import service as projects

_log = get_logger("nimbora.domains")
ACTIVE = ("requesting", "pending_validation", "issued")


class DomainNameError(NimboraError):
    status_code = 422
    code = "invalid-domain"
    title = "Invalid domain name"


@dataclass(frozen=True)
class _Start:
    workflow: str
    workflow_id: str
    arg: object


async def _environment(db: AsyncSession, ctx: OrgContext, project_slug: str, env_name: str):  # type: ignore[no-untyped-def]
    project = await projects.get_project(db, ctx, project_slug)
    return project, await projects.get_environment_row(db, ctx, project, env_name)


async def desired(db: AsyncSession, org_id: uuid.UUID, environment_id: uuid.UUID) -> list[str]:
    """The environment's names, oldest first (the first one is the certificate's main name)."""
    return list(
        (
            await db.execute(
                select(Domain.hostname)
                .where(Domain.org_id == org_id, Domain.environment_id == environment_id)
                .order_by(Domain.created_at, Domain.hostname)
            )
        ).scalars()
    )


async def certificates(
    db: AsyncSession, org_id: uuid.UUID, environment_id: uuid.UUID, *, lock: bool = False
) -> list[Certificate]:
    """Certificates that still exist (or will), newest first."""
    query = (
        select(Certificate)
        .where(
            Certificate.org_id == org_id,
            Certificate.environment_id == environment_id,
            Certificate.status != "deleted",
        )
        .order_by(Certificate.created_at.desc())
    )
    if lock:
        query = query.with_for_update()
    return list((await db.execute(query)).scalars())


def _attached(certs: list[Certificate], target: infra.DomainTarget | None) -> Certificate | None:
    if target is None or not target.certificate_arn:
        return None
    return next((c for c in certs if c.arn == target.certificate_arn), None)


def _start_certificate(cert: Certificate, settings: Settings) -> _Start:
    ref = CertificateRef(str(cert.id), str(cert.org_id), settings.certificate_poll_seconds)
    return _Start("RequestCertificate", f"certificate-{cert.id}", ref)


def _start_retire(cert: Certificate, settings: Settings) -> _Start:
    ref = CertificateRef(str(cert.id), str(cert.org_id), settings.certificate_poll_seconds)
    return _Start("RetireCertificate", f"certificate-retire-{cert.id}", ref)


async def _reconcile(
    db: AsyncSession, ctx: OrgContext, environment_id: uuid.UUID,
    target: infra.DomainTarget, settings: Settings,
) -> list[_Start]:  # fmt: skip
    """Make the certificates match the desired names. Call with the environment locked."""
    want = await desired(db, ctx.org_id, environment_id)
    certs = await certificates(db, ctx.org_id, environment_id, lock=True)
    attached = _attached(certs, target)
    keep: Certificate | None = None
    if want and attached is not None and set(want) <= set(attached.hostnames):
        keep = attached  # removing names: the attached certificate still covers the rest
    elif want:
        keep = next(
            (c for c in certs if c.status in ACTIVE and set(c.hostnames) == set(want)), None
        )
    starts: list[_Start] = []
    for cert in certs:
        if cert is attached or cert is keep or cert.status not in (*ACTIVE, "failed"):
            continue
        cert.status = "retiring"
        starts.append(_start_retire(cert, settings))
    if want and keep is None:
        cert = Certificate(
            org_id=ctx.org_id, environment_id=environment_id,
            connection_id=target.connection.id, region=target.certificate_region,
            hostnames=want, status="requesting", validation=[],
        )  # fmt: skip
        db.add(cert)
        await db.flush()
        starts.append(_start_certificate(cert, settings))
    return starts


async def _launch(temporal: TemporalConnection, starts: list[_Start]) -> None:
    if not starts:
        return
    client = await temporal.client()
    for s in starts:
        try:
            await client.start_workflow(
                s.workflow, s.arg, id=s.workflow_id, task_queue=temporal.task_queue
            )
        except Exception as exc:  # already running is fine; anything else is reported
            if type(exc).__name__ == "WorkflowAlreadyStartedError":
                continue
            _log.warning("domains_start_failed", workflow=s.workflow, error_type=type(exc).__name__)
            raise ServiceUnavailableError(
                "Saved, but the workflow service did not start. Try again in a moment."
            ) from exc


def _status(
    hostname: str, live: set[str], certs: list[Certificate], attached: Certificate | None
) -> DomainStatus:
    if hostname in live:
        return "live"
    for cert in certs:  # newest first
        if cert is attached or cert.status not in (*ACTIVE, "failed"):
            continue
        if hostname in cert.hostnames:
            return {
                "requesting": "requesting", "pending_validation": "validating",
                "issued": "ready", "failed": "failed",
            }[cert.status]  # type: ignore[return-value]  # fmt: skip
    if attached is not None and hostname in attached.hostnames:
        return "ready"  # covered by the attached certificate, not yet in the rule
    return "requesting"


async def list_domains(
    db: AsyncSession, ctx: OrgContext, *, project_slug: str, env_name: str
) -> DomainsOut:
    _, env = await _environment(db, ctx, project_slug, env_name)
    want = await desired(db, ctx.org_id, env.id)
    try:
        target = await infra.domain_target(db, ctx.org_id, env.id)
    except ConflictError as exc:  # for example the AWS connection is not verified any more
        return DomainsOut(
            target="aws", supported=False, reason=str(exc), dns_target=None,
            domains=[DomainOut(hostname=h, status="requesting", https_url=None) for h in want],
            records=[], certificate=None, plan_needed=False,
            max_domains=names.MAX_PER_ENVIRONMENT,
        )  # fmt: skip
    certs = await certificates(db, ctx.org_id, env.id)
    attached = _attached(certs, target)
    live = set(target.hostnames) if target else set()
    domains = [
        DomainOut(
            hostname=h,
            status=_status(h, live, certs, attached),
            https_url=f"https://{h}/" if h in live else None,
        )
        for h in want
    ]
    domains += [
        DomainOut(hostname=h, status="removing", https_url=None)
        for h in (target.hostnames if target else ())
        if h not in want
    ]
    current = next(
        (c for c in certs if c.status in (*ACTIVE, "failed") and c is not attached), None
    )
    shown = current or attached
    records: list[DnsRecord] = []
    seen: set[str] = set()
    for cert in [c for c in (current, attached) if c is not None]:
        for r in cert.validation or []:
            if r["hostname"] in want and r["name"] not in seen:
                seen.add(r["name"])
                records.append(DnsRecord(purpose="validation", **r))
    if target is not None and target.dns_target:
        records += [
            DnsRecord(purpose="traffic", hostname=h, type="CNAME", name=h, value=target.dns_target)
            for h in want
        ]
    kind: Literal["aws", "site", "local"]
    if target is None:
        supported, reason, kind = False, (
            "Custom domains need the environment to run on AWS (on ECS or as a static site). "
            "Local deployments get them later."
        ), "local"  # fmt: skip
    else:
        kind = "aws" if target.kind == "service" else "site"
        supported, reason = target.connection.domains_ready, None
        if not supported:
            reason = (
                "The AWS connection's role predates custom domains. Update the CloudFormation "
                "stack with the current template (5b-1), then verify the connection again."
            )
    covered = (attached is not None and set(want) <= set(attached.hostnames)) or any(
        c.status == "issued" and set(c.hostnames) == set(want) for c in certs
    )
    plan_needed = target is not None and set(want) != live and (not want or covered)
    return DomainsOut(
        target=kind, supported=supported, reason=reason,
        dns_target=target.dns_target if target else None, domains=domains, records=records,
        certificate=CertificateOut(
            status=shown.status, hostnames=list(shown.hostnames), error=shown.error
        ) if shown else None,
        plan_needed=plan_needed, max_domains=names.MAX_PER_ENVIRONMENT,
    )  # fmt: skip


async def _target_for_changes(
    db: AsyncSession, ctx: OrgContext, environment_id: uuid.UUID
) -> infra.DomainTarget:
    target = await infra.domain_target(db, ctx.org_id, environment_id)
    if target is None:
        raise ConflictError(
            "Custom domains need the environment to run on AWS (on ECS or as a static site)."
        )
    if not target.connection.domains_ready:
        raise ConflictError(
            "The AWS connection's role predates custom domains. Update the CloudFormation stack "
            "with the current template (5b-1), then verify the connection again."
        )
    return target


async def add_domain(
    db: AsyncSession, ctx: OrgContext, *, project_slug: str, env_name: str, hostname: str,
    settings: Settings, meta: RequestMeta, temporal: TemporalConnection,
) -> DomainsOut:  # fmt: skip
    try:
        name = names.normalize(hostname, apps_domain=settings.apps_domain)
    except names.InvalidDomainNameError as exc:
        raise DomainNameError(str(exc)) from exc
    project, env = await _environment(db, ctx, project_slug, env_name)
    await projects.lock_environment(db, ctx, env.id)
    target = await _target_for_changes(db, ctx, env.id)
    count = (
        await db.execute(
            select(func.count())
            .select_from(Domain)
            .where(Domain.org_id == ctx.org_id, Domain.environment_id == env.id)
        )
    ).scalar_one()
    if count >= names.MAX_PER_ENVIRONMENT:
        raise ConflictError(
            f"An environment can have at most {names.MAX_PER_ENVIRONMENT} custom domains."
        )
    await temporal.client()  # fail before writing anything if workflows are down
    db.add(
        Domain(
            org_id=ctx.org_id,
            project_id=project.id,
            environment_id=env.id,
            hostname=name,
            created_by_user_id=ctx.principal.user_id,
        )
    )
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise ConflictError(
            f"{name} is already used by an environment in this organization."
        ) from exc
    starts = await _reconcile(db, ctx, env.id, target, settings)
    audit.record(
        db, meta=meta, actor=ctx.principal.actor(), action="domain.add", org_id=ctx.org_id,
        target_type="environment", target_id=env.id, metadata={"hostname": name},
    )  # fmt: skip
    await db.flush()
    out = await list_domains(db, ctx, project_slug=project_slug, env_name=env_name)
    await db.commit()  # row-level security scope ends with the transaction: build `out` first
    await _launch(temporal, starts)
    return out


async def remove_domain(
    db: AsyncSession, ctx: OrgContext, *, project_slug: str, env_name: str, hostname: str,
    settings: Settings, meta: RequestMeta, temporal: TemporalConnection,
) -> DomainsOut:  # fmt: skip
    _, env = await _environment(db, ctx, project_slug, env_name)
    await projects.lock_environment(db, ctx, env.id)
    row = (
        await db.execute(
            select(Domain).where(
                Domain.org_id == ctx.org_id,
                Domain.environment_id == env.id,
                Domain.hostname == hostname.strip().lower().rstrip("."),
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError("This environment has no such domain.")
    await db.delete(row)
    await db.flush()
    target = await infra.domain_target(db, ctx.org_id, env.id)
    starts: list[_Start] = []
    if target is not None:
        await temporal.client()
        starts = await _reconcile(db, ctx, env.id, target, settings)
    else:  # no longer on AWS: certificates for names that are gone are not needed
        for cert in await certificates(db, ctx.org_id, env.id, lock=True):
            if cert.status in (*ACTIVE, "failed"):
                cert.status = "retiring"
                starts.append(_start_retire(cert, settings))
    audit.record(
        db, meta=meta, actor=ctx.principal.actor(), action="domain.remove", org_id=ctx.org_id,
        target_type="environment", target_id=env.id, metadata={"hostname": row.hostname},
    )  # fmt: skip
    await db.flush()
    out = await list_domains(db, ctx, project_slug=project_slug, env_name=env_name)
    await db.commit()  # row-level security scope ends with the transaction: build `out` first
    await _launch(temporal, starts)
    return out


async def retry_certificate(
    db: AsyncSession, ctx: OrgContext, *, project_slug: str, env_name: str,
    settings: Settings, meta: RequestMeta, temporal: TemporalConnection,
) -> DomainsOut:  # fmt: skip
    """Request a new certificate after ACM failed (for example once a CAA record is fixed)."""
    _, env = await _environment(db, ctx, project_slug, env_name)
    await projects.lock_environment(db, ctx, env.id)
    target = await _target_for_changes(db, ctx, env.id)
    certs = await certificates(db, ctx.org_id, env.id)
    if not any(c.status == "failed" for c in certs):
        raise ConflictError("No certificate failed; nothing to retry.")
    await temporal.client()
    starts = await _reconcile(db, ctx, env.id, target, settings)
    audit.record(
        db, meta=meta, actor=ctx.principal.actor(), action="domain.certificate_retry",
        org_id=ctx.org_id, target_type="environment", target_id=env.id,
    )  # fmt: skip
    await db.flush()
    out = await list_domains(db, ctx, project_slug=project_slug, env_name=env_name)
    await db.commit()  # row-level security scope ends with the transaction: build `out` first
    await _launch(temporal, starts)
    return out


async def plan_domains(
    db: AsyncSession, ctx: OrgContext, *, project_slug: str, env_name: str,
    settings: Settings, meta: RequestMeta, temporal: TemporalConnection,
) -> DomainPlanOut:  # fmt: skip
    """Plan attaching the environment's names (or detaching removed ones)."""
    _, env = await _environment(db, ctx, project_slug, env_name)
    target = await _target_for_changes(db, ctx, env.id)
    want = await desired(db, ctx.org_id, env.id)
    certs = await certificates(db, ctx.org_id, env.id)
    attached = _attached(certs, target)
    if set(want) == set(target.hostnames):
        raise ConflictError("The domains are already attached as listed.")
    cert: Certificate | None = None
    if want:
        if attached is not None and set(want) <= set(attached.hostnames):
            cert = attached
        else:
            cert = next(
                (c for c in certs if c.status == "issued" and set(c.hostnames) == set(want)), None
            )
        if cert is None or not cert.arn:
            raise ConflictError(
                "The certificate for these names is not issued yet. Create the validation records "
                "shown, then wait for ACM (it checks every few minutes)."
            )
    kind, plan = await infra.request_domain_plan(
        db, ctx, env.id, hostnames=want, certificate_arn=cert.arn if cert else None,
        meta=meta, temporal=temporal,
    )  # fmt: skip
    if kind != "network":
        ref = AttachRef(
            str(plan.id), str(ctx.org_id), str(env.id), settings.certificate_poll_seconds
        )
        await _launch(temporal, [_Start("AttachDomains", f"domains-attach-{plan.id}", ref)])
    return DomainPlanOut(kind=kind, plan=plan)  # type: ignore[arg-type]


# --- deletion guards ------------------------------------------------------------------------


async def _on_environments_deleting(db: AsyncSession, payload: events.ResourceDeleting) -> None:
    if not payload.environment_ids:
        return
    live = (
        await db.execute(
            select(func.count())
            .select_from(Certificate)
            .where(
                Certificate.org_id == payload.org_id,
                Certificate.environment_id.in_(payload.environment_ids),
                Certificate.status != "deleted",
            )
        )
    ).scalar_one()
    if live:
        raise ConflictError(
            "This environment has custom domain certificates in AWS. Remove its domains first."
        )


async def _on_connection_deleting(db: AsyncSession, payload: events.ConnectionDeleting) -> None:
    rows = list(
        (
            await db.execute(
                select(Certificate).where(
                    Certificate.org_id == payload.org_id,
                    Certificate.connection_id == payload.connection_id,
                )
            )
        ).scalars()
    )
    if any(c.status != "deleted" for c in rows):
        raise ConflictError(
            "Nimbora still has certificates in this account. Remove the custom domains first."
        )
    for row in rows:  # deleted certificates only keep history; they go with the connection
        await db.delete(row)
    await db.flush()


def configure_events() -> None:
    events.subscribe("cloud_connection.deleting", _on_connection_deleting)
    events.subscribe("environment.deleting", _on_environments_deleting)
    events.subscribe("project.deleting", _on_environments_deleting)
