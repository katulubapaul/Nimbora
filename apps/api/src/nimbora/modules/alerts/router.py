from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Response, status

from nimbora.core.deps import DbSession, Meta
from nimbora.core.runtime import Runtime, get_runtime
from nimbora.modules.alerts import service
from nimbora.modules.alerts.schemas import (
    AlertsOut,
    ChannelCreated,
    ChannelIn,
    ChannelOut,
    ChannelsOut,
    ChannelUpdate,
    RuleIn,
    RuleOut,
    RuleUpdate,
    TestResult,
)
from nimbora.modules.orgs.deps import AlertsWrite, EnvironmentRead, OrgRead

router = APIRouter(tags=["alerts"])
RuntimeDep = Annotated[Runtime, Depends(get_runtime)]
CHANNELS = "/orgs/{org_slug}/notification-channels"
RULES = "/orgs/{org_slug}/projects/{project_slug}/environments/{env_name}/alerts"


@router.get(CHANNELS, response_model=ChannelsOut)
async def list_channels(ctx: OrgRead, db: DbSession, runtime: RuntimeDep) -> ChannelsOut:
    return await service.list_channels(db, ctx, runtime.settings)


@router.post(CHANNELS, response_model=ChannelCreated, status_code=status.HTTP_201_CREATED)
async def create_channel(
    body: ChannelIn, ctx: AlertsWrite, db: DbSession, meta: Meta, runtime: RuntimeDep
) -> ChannelCreated:
    return await service.create_channel(db, ctx, body, settings=runtime.settings, meta=meta)


@router.patch(f"{CHANNELS}/{{channel_id}}", response_model=ChannelOut)
async def update_channel(
    channel_id: uuid.UUID, body: ChannelUpdate, ctx: AlertsWrite, db: DbSession, meta: Meta,
    runtime: RuntimeDep,
) -> ChannelOut:  # fmt: skip
    return await service.update_channel(
        db, ctx, channel_id, body, settings=runtime.settings, meta=meta
    )


@router.delete(f"{CHANNELS}/{{channel_id}}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_channel(
    channel_id: uuid.UUID, ctx: AlertsWrite, db: DbSession, meta: Meta
) -> Response:
    await service.delete_channel(db, ctx, channel_id, meta=meta)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(f"{CHANNELS}/{{channel_id}}/tests", response_model=TestResult)
async def test_channel(
    channel_id: uuid.UUID, ctx: AlertsWrite, db: DbSession, meta: Meta, runtime: RuntimeDep
) -> TestResult:
    return await service.test_channel(db, ctx, channel_id, temporal=runtime.temporal, meta=meta)


@router.get(RULES, response_model=AlertsOut)
async def list_alerts(
    project_slug: str, env_name: str, ctx: EnvironmentRead, db: DbSession, runtime: RuntimeDep
) -> AlertsOut:
    return await service.list_alerts(
        db, ctx, project_slug=project_slug, env_name=env_name, settings=runtime.settings
    )


@router.post(RULES, response_model=RuleOut, status_code=status.HTTP_201_CREATED)
async def create_rule(
    project_slug: str, env_name: str, body: RuleIn, ctx: AlertsWrite, db: DbSession, meta: Meta
) -> RuleOut:
    return await service.create_rule(
        db, ctx, project_slug=project_slug, env_name=env_name, body=body, meta=meta
    )


@router.patch(f"{RULES}/{{rule_id}}", response_model=RuleOut)
async def update_rule(
    project_slug: str, env_name: str, rule_id: uuid.UUID, body: RuleUpdate, ctx: AlertsWrite,
    db: DbSession, meta: Meta,
) -> RuleOut:  # fmt: skip
    return await service.update_rule(
        db, ctx, project_slug=project_slug, env_name=env_name, rule_id=rule_id, body=body,
        meta=meta,
    )  # fmt: skip


@router.delete(f"{RULES}/{{rule_id}}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_rule(
    project_slug: str, env_name: str, rule_id: uuid.UUID, ctx: AlertsWrite, db: DbSession,
    meta: Meta,
) -> Response:  # fmt: skip
    await service.delete_rule(
        db, ctx, project_slug=project_slug, env_name=env_name, rule_id=rule_id, meta=meta
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
