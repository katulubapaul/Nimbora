"""Infrastructure activities (worker side): assume the connection's role, run OpenTofu."""

from __future__ import annotations

import asyncio
import hashlib
import json
import shutil
import tempfile
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from temporalio import activity
from temporalio.exceptions import ApplicationError

from nimbora.core.config import Settings
from nimbora.core.db import utcnow
from nimbora.core.deps import RequestMeta, set_tenant
from nimbora.core.logging import get_logger
from nimbora.core.runtime import Runtime
from nimbora.modules.audit import service as audit
from nimbora.modules.audit.schemas import Actor
from nimbora.modules.infra import service, tofu
from nimbora.modules.infra.models import OPEN_PLAN_STATUSES, InfraPlan, InfraStack
from nimbora.modules.infra.workflow_types import (
    ACT_APPLY,
    ACT_DRIFT,
    ACT_DRIFT_TARGETS,
    ACT_FAIL,
    ACT_PLAN,
    USER_FACING_ERROR,
    PlanFailure,
    PlanRef,
    StackRef,
)
from nimbora.modules.orgs import service as orgs
from nimbora.modules.providers import service as providers
from nimbora.modules.providers.aws import app_secrets, sts, templates

_log = get_logger("nimbora.infra")
_SYSTEM = Actor(type="system")
_META = RequestMeta(request_id=None, ip=None, user_agent=None)


def user_error(message: str) -> ApplicationError:
    return ApplicationError(message, type=USER_FACING_ERROR, non_retryable=True)


class InfraActivities:
    def __init__(self, runtime: Runtime) -> None:
        self.runtime = runtime

    @property
    def settings(self) -> Settings:
        return self.runtime.settings

    async def _load(
        self, db: AsyncSession, ref: PlanRef, expected: str
    ) -> tuple[InfraPlan, InfraStack, providers.InfraConnection]:
        org = uuid.UUID(ref.org_id)
        await set_tenant(db, org)
        plan = (
            await db.execute(
                select(InfraPlan).where(
                    InfraPlan.org_id == org, InfraPlan.id == uuid.UUID(ref.plan_id)
                )
            )
        ).scalar_one_or_none()
        if plan is None:
            raise user_error("This plan no longer exists.")
        if plan.status != expected:
            raise user_error(f"This plan is {plan.status.replace('_', ' ')}.")
        stack = await db.get(InfraStack, plan.stack_id)
        if stack is None:
            raise user_error("The stack no longer exists.")
        try:
            conn = await providers.connection_for_infra(db, org, stack.connection_id)
        except Exception as exc:  # NimboraError subclasses carry user-facing messages
            raise user_error(str(exc)) from exc
        return plan, stack, conn

    async def _session(
        self, conn: providers.InfraConnection, plan_id: str
    ) -> sts.SessionCredentials:
        try:
            return await asyncio.to_thread(
                sts.assume,
                self.settings,
                role_arn=conn.role_arn,
                external_id=conn.external_id,
                session_name=f"nimbora-infra-{uuid.UUID(plan_id).hex[:16]}",
            )
        except sts.VerificationError as exc:
            raise user_error(str(exc)) from exc
        except sts.TransientError as exc:
            raise user_error("Nimbora could not reach AWS. Try again in a few minutes.") from exc

    def _workspace(
        self, root: Path, stack: InfraStack, conn: providers.InfraConnection, spec: dict[str, Any]
    ) -> tofu.Workspace:
        return tofu.prepare(
            self.settings,
            root,
            kind=stack.kind,
            region=stack.region,
            state_bucket=conn.state_bucket,
            state_key=stack.state_key,
            variables={"stack_id": stack.id.hex, **spec},
        )

    def _log(self, plan: InfraPlan, creds: sts.SessionCredentials) -> tofu.CappedLog:
        return tofu.CappedLog(
            self.runtime.artifacts.path_for(service.log_key(plan.org_id, plan.id)),
            self.settings.infra_log_max_bytes,
            [creds.access_key_id, creds.secret_access_key, creds.session_token],
        )

    async def _tofu(
        self, args: list[str], ws: tofu.Workspace, env: dict[str, str], log: tofu.CappedLog,
        *, capture: bool = False,
    ) -> tuple[int, bytes]:  # fmt: skip
        try:
            return await tofu.run(
                self.settings, args, ws=ws, env=env, log=log, heartbeat=activity.heartbeat,
                capture=capture,
            )  # fmt: skip
        except tofu.TofuError as exc:
            raise user_error(str(exc)) from exc

    @activity.defn(name=ACT_PLAN)
    async def plan(self, ref: PlanRef) -> str:
        async with self.runtime.db.sessionmaker() as db:
            plan, stack, conn = await self._load(db, ref, "planning")
            plan.started_at = utcnow()
            operation, spec = plan.operation, dict(plan.spec)
            await db.commit()
        creds = await self._session(conn, ref.plan_id)
        self.settings.infra_work_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="plan-", dir=self.settings.infra_work_dir) as tmp:
            ws = self._workspace(Path(tmp), stack, conn, spec)
            env = tofu.environment(ws, creds, stack.region)
            log = self._log(plan, creds)
            try:
                code, _ = await self._tofu(tofu.init_args(), ws, env, log)
                if code != 0:
                    raise user_error("OpenTofu could not initialize (state bucket or providers).")
                args = [
                    "plan",
                    "-input=false",
                    "-no-color",
                    "-detailed-exitcode",
                    "-out=plan.tfplan",
                ]
                code, _ = await self._tofu(
                    [*args, *(["-destroy"] if operation == "destroy" else [])], ws, env, log
                )
                if code == 1:
                    raise user_error("OpenTofu could not make a plan. See the output for details.")
                code_show, shown = await self._tofu(
                    ["show", "-json", "-no-color", "plan.tfplan"], ws, env, log, capture=True
                )
                if code_show != 0:
                    raise user_error("OpenTofu could not read its own plan.")
                summary = tofu.summarize(shown)
                plan_file = ws.module / "plan.tfplan"
                digest = hashlib.sha256(plan_file.read_bytes()).hexdigest()
                dest = self.runtime.artifacts.path_for(service.plan_key(plan.org_id, plan.id))
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(plan_file, dest)
                log.note(
                    f"Plan: {summary['add']} to add, {summary['change']} to change, "
                    f"{summary['destroy']} to destroy."
                )
            finally:
                log_bytes = log.close()
        no_changes = not summary["resources"]
        async with self.runtime.db.sessionmaker() as db:
            row, _, _ = await self._load(db, ref, "planning")
            row.summary, row.plan_sha256, row.log_bytes = summary, digest, log_bytes
            status = "no_changes" if no_changes else "awaiting_approval"
            row.status = status
            if no_changes:
                row.finished_at = utcnow()
            await db.commit()
        return status

    async def _delete_app_secret(
        self, environment_id: uuid.UUID, region: str, creds: sts.SessionCredentials,
        log: tofu.CappedLog,
    ) -> None:  # fmt: skip
        """The app is gone, so its secrets go too (recoverable for a few days). Best effort: the
        destroy already succeeded, so a failure here is reported, not raised."""
        sm = sts.client(self.settings, "secretsmanager", region, creds)
        try:
            deleted = await asyncio.to_thread(
                app_secrets.schedule_deletion, sm, environment_id=environment_id
            )
        except app_secrets.AppSecretsError as exc:
            name = templates.app_secret_name(environment_id)
            log.note(f"The app's secrets were not deleted: {exc} Delete {name} yourself.")
            return
        if deleted:
            log.note(
                f"Scheduled the app's secrets ({templates.app_secret_name(environment_id)}) for "
                f"deletion in {app_secrets.RECOVERY_DAYS} days."
            )

    @activity.defn(name=ACT_APPLY)
    async def apply(self, ref: PlanRef) -> str:
        async with self.runtime.db.sessionmaker() as db:
            plan, stack, conn = await self._load(db, ref, "applying")
            operation, spec, expected = plan.operation, dict(plan.spec), plan.plan_sha256
            await db.commit()
        saved = self.runtime.artifacts.path_for(service.plan_key(plan.org_id, plan.id))
        if not saved.exists() or hashlib.sha256(saved.read_bytes()).hexdigest() != expected:
            raise user_error("The saved plan is missing or was modified. Plan again.")
        creds = await self._session(conn, ref.plan_id)
        # From here on OpenTofu may change real resources: a failure marks the stack failed.
        async with self.runtime.db.sessionmaker() as db:
            row, _, _ = await self._load(db, ref, "applying")
            row.apply_started_at = utcnow()
            await db.commit()
        self.settings.infra_work_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="apply-", dir=self.settings.infra_work_dir) as tmp:
            ws = self._workspace(Path(tmp), stack, conn, spec)
            shutil.copyfile(saved, ws.module / "plan.tfplan")
            env = tofu.environment(ws, creds, stack.region)
            log = self._log(plan, creds)
            try:
                log.note("Applying the approved plan.")
                code, _ = await self._tofu(tofu.init_args(), ws, env, log)
                if code != 0:
                    raise user_error("OpenTofu could not initialize (state bucket or providers).")
                code, _ = await self._tofu(
                    ["apply", "-input=false", "-no-color", "plan.tfplan"], ws, env, log
                )
                if code != 0:
                    text = log.path.read_text(errors="replace")
                    if "Saved plan is stale" in text:
                        raise user_error(
                            "The infrastructure changed after this plan was made. Plan again."
                        )
                    raise user_error("OpenTofu could not apply the plan. See the output.")
                outputs: dict[str, Any] = {}
                if operation == "apply":
                    code, shown = await self._tofu(
                        ["output", "-json", "-no-color"], ws, env, log, capture=True
                    )
                    if code != 0:
                        raise user_error("Applied, but OpenTofu could not read the outputs.")
                    outputs = {k: v.get("value") for k, v in json.loads(shown).items()}
                elif stack.kind == "service" and stack.environment_id is not None:
                    await self._delete_app_secret(stack.environment_id, stack.region, creds, log)
            finally:
                log_bytes = log.close()
        async with self.runtime.db.sessionmaker() as db:
            row, stack_row, _ = await self._load(db, ref, "applying")
            now = utcnow()
            row.status, row.finished_at, row.log_bytes = "applied", now, log_bytes
            if operation == "destroy":
                stack_row.status, stack_row.outputs, stack_row.spec = "destroyed", {}, {}
            else:
                stack_row.status, stack_row.outputs, stack_row.spec = "ready", outputs, spec
            stack_row.last_applied_at = now
            audit.record(
                db, meta=_META, actor=_SYSTEM, org_id=row.org_id,
                action=f"infra.{operation}_applied",
                target_type="infra_plan", target_id=row.id,
                metadata={"stack": service.stack_name(stack_row), "summary": row.summary},
            )  # fmt: skip
            await db.commit()
        return "applied"

    @activity.defn(name=ACT_FAIL)
    async def mark_failed(self, inp: PlanFailure) -> None:
        async with self.runtime.db.sessionmaker() as db:
            org = uuid.UUID(inp.org_id)
            await set_tenant(db, org)
            plan = (
                await db.execute(
                    select(InfraPlan).where(
                        InfraPlan.org_id == org, InfraPlan.id == uuid.UUID(inp.plan_id)
                    )
                )
            ).scalar_one_or_none()
            if plan is None or plan.status not in ("planning", "applying"):
                return
            was_applying = plan.status == "applying" and plan.apply_started_at is not None
            phase = "apply" if plan.status == "applying" else "plan"
            plan.status, plan.error, plan.finished_at = "failed", inp.message[:2000], utcnow()
            path = self.runtime.artifacts.path_for(service.log_key(plan.org_id, plan.id))
            plan.log_bytes = path.stat().st_size if path.exists() else 0
            if was_applying:
                stack = await db.get(InfraStack, plan.stack_id)
                if stack is not None:
                    stack.status = "failed"  # state may be partly applied; plan again to converge
            audit.record(
                db, meta=_META, actor=_SYSTEM, org_id=plan.org_id, action="infra.run_failed",
                target_type="infra_plan", target_id=plan.id, outcome="failure",
                metadata={
                    "error": inp.message[:500], "phase": phase
                },
            )  # fmt: skip
            await db.commit()

    @activity.defn(name=ACT_DRIFT_TARGETS)
    async def drift_targets(self) -> list[StackRef]:
        """Every applied stack without an open plan, organization by organization (RLS)."""
        refs: list[StackRef] = []
        async with self.runtime.db.sessionmaker() as db:
            for org_id in await orgs.all_org_ids(db):
                await set_tenant(db, org_id)
                open_stacks = select(InfraPlan.stack_id).where(
                    InfraPlan.org_id == org_id, InfraPlan.status.in_(OPEN_PLAN_STATUSES)
                )
                rows = await db.execute(
                    select(InfraStack.id).where(
                        InfraStack.org_id == org_id,
                        InfraStack.status.in_(("ready", "failed")),
                        InfraStack.id.not_in(open_stacks),
                    )
                )
                refs += [StackRef(str(sid), str(org_id)) for sid in rows.scalars()]
                await db.commit()
        return refs

    @activity.defn(name=ACT_DRIFT)
    async def check_drift(self, ref: StackRef) -> str:
        org = uuid.UUID(ref.org_id)
        async with self.runtime.db.sessionmaker() as db:
            await set_tenant(db, org)
            stack = await db.get(InfraStack, uuid.UUID(ref.stack_id))
            if stack is None or stack.status not in ("ready", "failed") or not stack.spec:
                return "skipped"
            try:
                conn = await providers.connection_for_infra(db, org, stack.connection_id)
            except Exception as exc:
                stack.drift_status, stack.drift_error = "error", str(exc)[:500]
                stack.drift_checked_at = utcnow()
                await db.commit()
                return "error"
            kind, spec = stack.kind, dict(stack.spec)
            await db.commit()
        status, drift, error = "error", [], None
        try:
            creds = await self._session(conn, ref.stack_id)
            self.settings.infra_work_dir.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(
                prefix="drift-", dir=self.settings.infra_work_dir
            ) as tmp:
                ws = self._workspace(Path(tmp), stack, conn, spec)
                env = tofu.environment(ws, creds, stack.region)
                log = tofu.CappedLog(
                    Path(tmp) / "drift.log", self.settings.infra_log_max_bytes,
                    [creds.access_key_id, creds.secret_access_key, creds.session_token],
                )  # fmt: skip
                try:
                    code, _ = await self._tofu(tofu.init_args(), ws, env, log)
                    if code != 0:
                        raise user_error("OpenTofu could not initialize.")
                    # -lock=false: a read-only comparison must not block approved applies.
                    args = [
                        "plan",
                        "-refresh-only",
                        "-lock=false",
                        "-input=false",
                        "-no-color",
                        "-detailed-exitcode",
                        "-out=drift.tfplan",
                    ]
                    code, _ = await self._tofu(args, ws, env, log)
                    if code == 1:
                        raise user_error("OpenTofu could not compare the stack with AWS.")
                    code, shown = await self._tofu(
                        ["show", "-json", "-no-color", "drift.tfplan"], ws, env, log, capture=True
                    )
                    if code != 0:
                        raise user_error("OpenTofu could not read the comparison.")
                    drift = tofu.summarize_drift(
                        shown,
                        ignore=tofu.EMULATOR_DRIFT_IGNORES
                        if self.settings.aws_endpoint_url
                        else None,
                    )
                    status = "drifted" if drift else "in_sync"
                finally:
                    log.close()
        except ApplicationError as exc:
            error = str(exc)[:500]
        async with self.runtime.db.sessionmaker() as db:
            await set_tenant(db, org)
            row = await db.get(InfraStack, uuid.UUID(ref.stack_id))
            if row is None:
                return "skipped"
            was = row.drift_status
            row.drift_status, row.drift, row.drift_error = status, drift, error
            row.drift_checked_at = utcnow()
            if status == "drifted" and was != "drifted":
                audit.record(
                    db, meta=_META, actor=_SYSTEM, org_id=org, action="infra.drift_detected",
                    target_type="infra_stack", target_id=row.id,
                    metadata={
                        "stack": service.stack_name(row),
                        "resources": [d["address"] for d in drift],
                    },
                )  # fmt: skip
            await db.commit()
        _log.info("drift_checked", stack=ref.stack_id, status=status, kind=kind)
        return status

    def all(self) -> list[object]:
        return [self.plan, self.apply, self.mark_failed, self.drift_targets, self.check_drift]
