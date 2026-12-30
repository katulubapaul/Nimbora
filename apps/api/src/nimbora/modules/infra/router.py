from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from nimbora.core.deps import DbSession, Meta
from nimbora.core.pagination import DEFAULT_LIMIT, CursorParam, LimitParam, Page
from nimbora.core.runtime import Runtime, get_runtime
from nimbora.modules.infra import service
from nimbora.modules.infra.schemas import (
    DecisionIn,
    DestroyPlanIn,
    NetworkPlanIn,
    PlanLogOut,
    PlanOut,
    PostgresPlanIn,
    ServicePlanIn,
    SitePlanIn,
    StackOut,
)
from nimbora.modules.orgs.deps import InfraApprove, InfraRead, InfraWrite

router = APIRouter(tags=["infrastructure"])
RuntimeDep = Annotated[Runtime, Depends(get_runtime)]
BASE = "/orgs/{org_slug}/infra"


@router.get(f"{BASE}/stacks", response_model=list[StackOut])
async def list_stacks(
    ctx: InfraRead, db: DbSession, connection_id: Annotated[uuid.UUID | None, Query()] = None
) -> list[StackOut]:
    return await service.list_stacks(db, ctx, connection_id=connection_id)


@router.get(f"{BASE}/stacks/{{stack_id}}", response_model=StackOut)
async def get_stack(stack_id: uuid.UUID, ctx: InfraRead, db: DbSession) -> StackOut:
    return await service.get_stack(db, ctx, stack_id)


@router.get(f"{BASE}/stacks/{{stack_id}}/plans", response_model=Page[PlanOut])
async def list_plans(
    stack_id: uuid.UUID, ctx: InfraRead, db: DbSession, limit: LimitParam = DEFAULT_LIMIT,
    cursor: CursorParam = None,
) -> Page[PlanOut]:  # fmt: skip
    return await service.list_plans(db, ctx, stack_id, limit=limit, cursor=cursor)


@router.post(f"{BASE}/network-plans", response_model=PlanOut, status_code=202)
async def plan_network(
    body: NetworkPlanIn, ctx: InfraWrite, db: DbSession, meta: Meta, runtime: RuntimeDep
) -> PlanOut:
    return await service.request_network_plan(db, ctx, body, meta=meta, temporal=runtime.temporal)


@router.post(f"{BASE}/service-plans", response_model=PlanOut, status_code=202)
async def plan_service(
    body: ServicePlanIn, ctx: InfraWrite, db: DbSession, meta: Meta, runtime: RuntimeDep
) -> PlanOut:
    return await service.request_service_plan(db, ctx, body, meta=meta, temporal=runtime.temporal)


@router.post(f"{BASE}/postgres-plans", response_model=PlanOut, status_code=202)
async def plan_postgres(
    body: PostgresPlanIn, ctx: InfraWrite, db: DbSession, meta: Meta, runtime: RuntimeDep
) -> PlanOut:
    return await service.request_postgres_plan(db, ctx, body, meta=meta, temporal=runtime.temporal)


@router.post(f"{BASE}/site-plans", response_model=PlanOut, status_code=202)
async def plan_site(
    body: SitePlanIn, ctx: InfraWrite, db: DbSession, meta: Meta, runtime: RuntimeDep
) -> PlanOut:
    return await service.request_site_plan(db, ctx, body, meta=meta, temporal=runtime.temporal)


@router.post(f"{BASE}/stacks/{{stack_id}}/replans", response_model=PlanOut, status_code=202)
async def replan(
    stack_id: uuid.UUID, ctx: InfraWrite, db: DbSession, meta: Meta, runtime: RuntimeDep
) -> PlanOut:
    return await service.request_replan(db, ctx, stack_id, meta=meta, temporal=runtime.temporal)


@router.post(f"{BASE}/stacks/{{stack_id}}/drift-checks", response_model=StackOut, status_code=202)
async def check_drift(
    stack_id: uuid.UUID, ctx: InfraWrite, db: DbSession, meta: Meta, runtime: RuntimeDep
) -> StackOut:
    return await service.request_drift_check(
        db, ctx, stack_id, meta=meta, temporal=runtime.temporal
    )


@router.post(f"{BASE}/stacks/{{stack_id}}/destroy-plans", response_model=PlanOut, status_code=202)
async def plan_destroy(
    stack_id: uuid.UUID, body: DestroyPlanIn, ctx: InfraWrite, db: DbSession, meta: Meta,
    runtime: RuntimeDep,
) -> PlanOut:  # fmt: skip
    return await service.request_destroy_plan(
        db, ctx, stack_id, body, meta=meta, temporal=runtime.temporal
    )


@router.get(f"{BASE}/plans/{{plan_id}}", response_model=PlanOut)
async def get_plan(plan_id: uuid.UUID, ctx: InfraRead, db: DbSession) -> PlanOut:
    return await service.get_plan(db, ctx, plan_id)


@router.get(f"{BASE}/plans/{{plan_id}}/log", response_model=PlanLogOut)
async def plan_log(
    plan_id: uuid.UUID, ctx: InfraRead, db: DbSession, runtime: RuntimeDep
) -> PlanLogOut:
    return await service.plan_log(db, ctx, plan_id, runtime.artifacts)


@router.post(f"{BASE}/plans/{{plan_id}}/approve", response_model=PlanOut)
async def approve(
    plan_id: uuid.UUID, ctx: InfraApprove, db: DbSession, meta: Meta, runtime: RuntimeDep,
    body: DecisionIn | None = None,
) -> PlanOut:  # fmt: skip
    return await service.decide(
        db, ctx, plan_id, body or DecisionIn(), approve=True, meta=meta, temporal=runtime.temporal
    )


@router.post(f"{BASE}/plans/{{plan_id}}/reject", response_model=PlanOut)
async def reject(
    plan_id: uuid.UUID, ctx: InfraApprove, db: DbSession, meta: Meta, runtime: RuntimeDep
) -> PlanOut:
    return await service.decide(
        db, ctx, plan_id, DecisionIn(), approve=False, meta=meta, temporal=runtime.temporal
    )


@router.post(f"{BASE}/plans/{{plan_id}}/discard", response_model=PlanOut)
async def discard(plan_id: uuid.UUID, ctx: InfraWrite, db: DbSession, meta: Meta) -> PlanOut:
    return await service.discard(db, ctx, plan_id, meta=meta)
