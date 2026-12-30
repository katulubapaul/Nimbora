"""Domain activities (worker side): ACM requests, checks, and deletions."""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import asdict

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from temporalio import activity
from temporalio.exceptions import ApplicationError

from nimbora.core.db import utcnow
from nimbora.core.deps import RequestMeta, set_tenant
from nimbora.core.errors import NimboraError
from nimbora.core.runtime import Runtime
from nimbora.modules.audit import service as audit
from nimbora.modules.audit.schemas import Actor
from nimbora.modules.domains import service
from nimbora.modules.domains.models import Certificate
from nimbora.modules.domains.workflow_types import (
    ACT_AFTER_ATTACH,
    ACT_CHECK,
    ACT_DELETE,
    ACT_PLAN_STATE,
    ACT_REQUEST,
    USER_FACING_ERROR,
    AttachOutcome,
    AttachRef,
    CertificateRef,
)
from nimbora.modules.infra import service as infra
from nimbora.modules.providers import service as providers
from nimbora.modules.providers.aws import certificates as acm_api
from nimbora.modules.providers.aws import sts

_SYSTEM = Actor(type="system")
_META = RequestMeta(request_id=None, ip=None, user_agent=None)


def user_error(message: str) -> ApplicationError:
    return ApplicationError(message, type=USER_FACING_ERROR, non_retryable=True)


class DomainActivities:
    def __init__(self, runtime: Runtime) -> None:
        self.runtime = runtime

    async def _cert(self, db: AsyncSession, ref: CertificateRef) -> Certificate | None:
        org = uuid.UUID(ref.org_id)
        await set_tenant(db, org)
        return (
            await db.execute(
                select(Certificate)
                .where(Certificate.org_id == org, Certificate.id == uuid.UUID(ref.certificate_id))
                .with_for_update()
            )
        ).scalar_one_or_none()

    async def _acm(self, db: AsyncSession, cert: Certificate) -> object:
        try:
            conn = await providers.connection_for_infra(db, cert.org_id, cert.connection_id)
        except NimboraError as exc:
            raise user_error(str(exc)) from exc
        try:
            creds = await asyncio.to_thread(
                sts.assume, self.runtime.settings, role_arn=conn.role_arn,
                external_id=conn.external_id, session_name=f"nimbora-certs-{cert.id.hex[:16]}",
            )  # fmt: skip
        except sts.VerificationError as exc:
            raise user_error(str(exc)) from exc
        except sts.TransientError as exc:
            raise ApplicationError("AWS unreachable", type="AwsUnavailable") from exc
        return sts.client(self.runtime.settings, "acm", cert.region, creds)

    @staticmethod
    def _fail(db: AsyncSession, cert: Certificate, message: str) -> str:
        cert.status, cert.error = "failed", message[:500]
        audit.record(
            db, meta=_META, actor=_SYSTEM, org_id=cert.org_id, action="certificate.failed",
            target_type="environment", target_id=cert.environment_id,
            metadata={"hostnames": cert.hostnames, "error": cert.error},
        )  # fmt: skip
        return "failed"

    async def _refresh(self, db: AsyncSession, cert: Certificate, acm: object) -> str:
        try:
            state = await asyncio.to_thread(acm_api.describe, acm, cert.arn or "")
        except acm_api.CertificateError as exc:
            if exc.retryable:
                raise ApplicationError(str(exc), type="AcmBusy") from exc
            return self._fail(db, cert, str(exc))
        if state.records:
            cert.validation = [asdict(r) for r in state.records]
        if state.status == "ISSUED":
            cert.status, cert.issued_at, cert.error = "issued", utcnow(), None
            audit.record(
                db, meta=_META, actor=_SYSTEM, org_id=cert.org_id, action="certificate.issued",
                target_type="environment", target_id=cert.environment_id,
                metadata={"hostnames": cert.hostnames},
            )  # fmt: skip
        elif state.status in ("FAILED", "VALIDATION_TIMED_OUT", "REVOKED", "EXPIRED", "MISSING"):
            self._fail(db, cert, state.reason or f"ACM reports the certificate as {state.status}.")
        return cert.status

    @activity.defn(name=ACT_REQUEST)
    async def request_certificate(self, ref: CertificateRef) -> str:
        async with self.runtime.db.sessionmaker() as db:
            cert = await self._cert(db, ref)  # locked: a retirement waits for this request
            if cert is None:
                return "deleted"
            if cert.status == "retiring" and not cert.arn:
                cert.status = "deleted"  # superseded before it reached ACM
                await db.commit()
                return "deleted"
            if cert.status != "requesting":
                await db.commit()
                return cert.status
            acm = await self._acm(db, cert)
            try:
                cert.arn = await asyncio.to_thread(
                    acm_api.request, acm, hostnames=list(cert.hostnames),
                    token=cert.id.hex[:32], environment_id=cert.environment_id,
                )  # fmt: skip
            except acm_api.CertificateError as exc:
                if exc.retryable:
                    raise ApplicationError(str(exc), type="AcmBusy") from exc
                status = self._fail(db, cert, str(exc))
                await db.commit()
                return status
            cert.status = "pending_validation"
            status = await self._refresh(db, cert, acm)  # records often appear within seconds
            await db.commit()
            return status

    @activity.defn(name=ACT_CHECK)
    async def check_certificate(self, ref: CertificateRef) -> str:
        async with self.runtime.db.sessionmaker() as db:
            cert = await self._cert(db, ref)
            if cert is None:
                return "deleted"
            if cert.status != "pending_validation" or not cert.arn:
                await db.commit()
                return cert.status
            acm = await self._acm(db, cert)
            status = await self._refresh(db, cert, acm)
            await db.commit()
            return status

    @activity.defn(name=ACT_DELETE)
    async def delete_certificate(self, ref: CertificateRef) -> bool:
        """True when the certificate is gone (or not ours to delete any more)."""
        async with self.runtime.db.sessionmaker() as db:
            cert = await self._cert(db, ref)
            if cert is None or cert.status == "deleted":
                return True
            if cert.status != "retiring":
                await db.commit()
                return True  # back in use (for example re-added); keep it
            if not cert.arn:
                cert.status = "deleted"
                await db.commit()
                return True
            acm = await self._acm(db, cert)
            try:
                gone = await asyncio.to_thread(acm_api.delete, acm, cert.arn)
            except acm_api.CertificateError as exc:
                if exc.retryable:
                    raise ApplicationError(str(exc), type="AcmBusy") from exc
                cert.error = str(exc)[:500]
                await db.commit()
                raise user_error(str(exc)) from exc
            if gone:
                cert.status = "deleted"
            await db.commit()
            return gone

    @activity.defn(name=ACT_PLAN_STATE)
    async def plan_state(self, ref: AttachRef) -> str:
        async with self.runtime.db.sessionmaker() as db:
            org = uuid.UUID(ref.org_id)
            await set_tenant(db, org)
            state = await infra.plan_state(db, org, uuid.UUID(ref.plan_id))
            await db.commit()
            return state or "gone"

    @activity.defn(name=ACT_AFTER_ATTACH)
    async def after_attach(self, ref: AttachRef) -> AttachOutcome:
        """The domain plan applied: certificates neither attached nor wanted are retired."""
        async with self.runtime.db.sessionmaker() as db:
            org, env = uuid.UUID(ref.org_id), uuid.UUID(ref.environment_id)
            await set_tenant(db, org)
            try:
                target = await infra.domain_target(db, org, env)
            except NimboraError:
                target = None
            want = set(await service.desired(db, org, env))
            retire: list[str] = []
            for cert in await service.certificates(db, org, env, lock=True):
                attached = target is not None and cert.arn == target.certificate_arn
                if attached or cert.status != "issued" or set(cert.hostnames) == want:
                    continue
                cert.status = "retiring"
                retire.append(str(cert.id))
            await db.commit()
            return AttachOutcome(state="applied", retire=retire)

    def all(self) -> list[object]:
        return [
            self.request_certificate,
            self.check_certificate,
            self.delete_certificate,
            self.plan_state,
            self.after_attach,
        ]
