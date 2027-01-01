"""Cost activities (worker side): read Cost Explorer and store daily costs per stack."""

from __future__ import annotations

import asyncio
import uuid

from sqlalchemy import delete
from temporalio import activity
from temporalio.exceptions import ApplicationError

from nimbora.core.db import utcnow
from nimbora.core.deps import set_tenant
from nimbora.core.errors import NimboraError
from nimbora.core.runtime import Runtime
from nimbora.modules.costs import service
from nimbora.modules.costs.models import UNATTRIBUTED, CostEntry, CostSync
from nimbora.modules.costs.workflow_types import ACT_CONNECTIONS, ACT_REFRESH, ConnectionRef
from nimbora.modules.infra import service as infra
from nimbora.modules.orgs import service as orgs
from nimbora.modules.providers import service as providers
from nimbora.modules.providers.aws import costexplorer, sts


class CostActivities:
    def __init__(self, runtime: Runtime) -> None:
        self.runtime = runtime

    @activity.defn(name=ACT_CONNECTIONS)
    async def connections(self) -> list[ConnectionRef]:
        refs: list[ConnectionRef] = []
        async with self.runtime.db.sessionmaker() as db:
            for org_id in await orgs.all_org_ids(db):
                await set_tenant(db, org_id)
                for cid in await infra.connections_with_stacks(db, org_id):
                    try:
                        conn = await providers.connection_for_infra(db, org_id, cid)
                    except NimboraError:
                        continue
                    if conn.costs_ready:
                        refs.append(ConnectionRef(str(org_id), str(cid)))
                await db.commit()
        return refs

    async def _set(self, org: uuid.UUID, cid: uuid.UUID, **fields: object) -> None:
        async with self.runtime.db.sessionmaker() as db:
            await set_tenant(db, org)
            sync = await db.get(CostSync, cid)
            if sync is None:
                sync = CostSync(connection_id=cid, org_id=org)
                db.add(sync)
            for k, v in fields.items():
                setattr(sync, k, v)
            await db.commit()

    @activity.defn(name=ACT_REFRESH)
    async def refresh(self, ref: ConnectionRef) -> str:
        org, cid = uuid.UUID(ref.org_id), uuid.UUID(ref.connection_id)
        async with self.runtime.db.sessionmaker() as db:
            await set_tenant(db, org)
            try:
                conn = await providers.connection_for_infra(db, org, cid)
            except NimboraError as exc:
                await db.commit()
                await self._set(org, cid, status="failed", error=str(exc)[:500])
                return "failed"
            stacks = await infra.stack_index(db, org, cid)
            await db.commit()
        await self._set(org, cid, status="running")
        try:
            creds = await asyncio.to_thread(
                sts.assume, self.runtime.settings, role_arn=conn.role_arn,
                external_id=conn.external_id, session_name=f"nimbora-costs-{cid.hex[:16]}",
            )  # fmt: skip
        except (sts.VerificationError, sts.TransientError) as exc:
            await self._set(org, cid, status="failed", error=str(exc)[:500])
            return "failed"
        ce = sts.client(self.runtime.settings, "ce", costexplorer.REGION, creds)
        today = service.today()
        try:
            costs = await asyncio.to_thread(costexplorer.read, ce, today)
            tag = await asyncio.to_thread(costexplorer.tag_status, ce)
        except costexplorer.CostError as exc:
            await self._set(org, cid, status="failed", error=str(exc)[:500])
            if "rate limiting" in str(exc) or "could not reach" in str(exc):
                raise ApplicationError(str(exc), type="CostsUnavailable") from exc
            return "failed"
        start, _ = costexplorer.period(today)
        async with self.runtime.db.sessionmaker() as db:
            await set_tenant(db, org)
            # Replace the period: AWS revises recent days (estimates become final).
            await db.execute(
                delete(CostEntry).where(
                    CostEntry.org_id == org, CostEntry.connection_id == cid, CostEntry.day >= start
                )
            )
            merged: dict[tuple[object, str], CostEntry] = {}
            for c in costs:
                key = c.stack if c.stack in stacks else UNATTRIBUTED
                kind, env_id, _ = stacks.get(key, (None, None, ""))
                row = merged.get((c.day, key))
                if row is None:
                    row = CostEntry(
                        org_id=org, connection_id=cid, day=c.day, stack_key=key, stack_kind=kind,
                        environment_id=env_id if kind in service.ENVIRONMENT_KINDS else None,
                        amount=0.0, currency=c.currency, estimated=c.estimated,
                    )  # fmt: skip
                    merged[(c.day, key)] = row
                    db.add(row)
                row.amount += c.amount
                row.estimated = row.estimated or c.estimated
            sync = await db.get(CostSync, cid)
            if sync is None:
                sync = CostSync(connection_id=cid, org_id=org)
                db.add(sync)
            sync.status, sync.refreshed_at, sync.tag_status, sync.error = "ok", utcnow(), tag, None
            await db.commit()
        return "ok"

    def all(self) -> list[object]:
        return [self.connections, self.refresh]
