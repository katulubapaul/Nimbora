"""Cloud connection activities (worker side). Only the worker holds AWS credentials."""

from __future__ import annotations

import asyncio
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from temporalio import activity

from nimbora.core.db import utcnow
from nimbora.core.deps import RequestMeta, set_tenant
from nimbora.core.logging import get_logger
from nimbora.core.runtime import Runtime
from nimbora.modules.audit import service as audit
from nimbora.modules.audit.schemas import Actor
from nimbora.modules.providers.aws import sts, templates
from nimbora.modules.providers.models import CloudConnection
from nimbora.modules.providers.workflow_types import (
    ACT_FAIL,
    ACT_VERIFY,
    VerifyFailure,
    VerifyInput,
)

_log = get_logger("nimbora.providers")
_SYSTEM = Actor(type="system")
_META = RequestMeta(request_id=None, ip=None, user_agent=None)


class ProviderActivities:
    def __init__(self, runtime: Runtime) -> None:
        self.runtime = runtime

    async def _current(
        self, db: AsyncSession, connection_id: str, org_id: str, role_arn: str
    ) -> CloudConnection | None:
        """The connection, unless it was deleted or its role changed since verification began."""
        await set_tenant(db, uuid.UUID(org_id))
        c = (
            await db.execute(
                select(CloudConnection).where(
                    CloudConnection.org_id == uuid.UUID(org_id),
                    CloudConnection.id == uuid.UUID(connection_id),
                )
            )
        ).scalar_one_or_none()
        return c if c is not None and c.role_arn == role_arn else None

    def _record(self, db: AsyncSession, c: CloudConnection, ok: bool, message: str | None) -> None:
        audit.record(
            db, meta=_META, actor=_SYSTEM, org_id=c.org_id, target_type="cloud_connection",
            target_id=c.id, action="cloud_connection.verify_result",
            outcome="success" if ok else "failure",
            metadata={"account_id": c.account_id, **({"error": message} if message else {})},
        )  # fmt: skip

    @activity.defn(name=ACT_VERIFY)
    async def verify(self, inp: VerifyInput) -> str:
        async with self.runtime.db.sessionmaker() as db:
            c = await self._current(db, inp.connection_id, inp.org_id, inp.role_arn)
            if c is None:
                return "stale"
            external_id = c.external_id
            bucket = templates.state_bucket_name(templates.account_of(inp.role_arn), c.id)
            region = c.default_region
            execution_role = templates.execution_role_name(c.id)
            key_alias = templates.secrets_key_alias(c.id)
            await db.commit()
        try:
            result = await asyncio.to_thread(
                sts.verify,
                self.runtime.settings,
                role_arn=inp.role_arn,
                external_id=external_id,
                session_name=f"nimbora-verify-{uuid.UUID(inp.connection_id).hex[:12]}",
                state_bucket=bucket,
                execution_role=execution_role,
                secrets_key_alias=key_alias,
                region=region,
            )
            ok, message = True, None
        except sts.VerificationError as exc:
            ok, message, result = False, str(exc), None
        except sts.TransientError as exc:
            _log.warning("aws_verify_transient", error=str(exc))
            raise  # retried by the workflow
        async with self.runtime.db.sessionmaker() as db:
            c = await self._current(db, inp.connection_id, inp.org_id, inp.role_arn)
            if c is None:
                return "stale"
            now = utcnow()
            c.last_checked_at = now
            if ok and result is not None:
                c.status, c.last_error, c.verified_at = "verified", None, now
                c.account_id = result.account_id
                # Each template version adds a resource the role can see: 4b the state bucket,
                # 4c the task execution role. Their presence identifies the deployed version.
                c.template_version = (
                    result.template_tag
                    if result.template_tag in templates.TEMPLATE_VERSIONS
                    else "4d-1" if result.secrets_key_ok
                    else "4c-1" if result.execution_role_ok
                    else "4b-1" if result.state_bucket_ok
                    else "4a-1"
                )  # fmt: skip
            else:
                c.status, c.last_error = "failed", message
            self._record(db, c, ok, message)
            await db.commit()
        return "verified" if ok else "failed"

    @activity.defn(name=ACT_FAIL)
    async def mark_failed(self, inp: VerifyFailure) -> None:
        async with self.runtime.db.sessionmaker() as db:
            c = await self._current(db, inp.connection_id, inp.org_id, inp.role_arn)
            if c is None or c.status != "verifying":
                return
            c.status, c.last_error, c.last_checked_at = "failed", inp.message, utcnow()
            self._record(db, c, False, inp.message)
            await db.commit()

    def all(self) -> list[object]:
        return [self.verify, self.mark_failed]
