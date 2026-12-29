"""GitHub webhook receiver. In the API layer because it combines sources (verification, push
tracking) with builds (automatic builds on push)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request

from nimbora.core.deps import DbSession, Meta
from nimbora.core.errors import NimboraError
from nimbora.core.runtime import Runtime, get_runtime
from nimbora.modules.builds import service as builds
from nimbora.modules.sources import service as sources
from nimbora.modules.sources.schemas import WebhookResult

router = APIRouter(tags=["integrations"])


class MissingHeaderError(NimboraError):
    status_code = 400
    code = "bad-request"
    title = "Missing webhook headers"


@router.post(
    "/integrations/github/webhook",
    response_model=WebhookResult,
    summary="GitHub webhook receiver (HMAC-verified, no session)",
)
async def github_webhook(
    request: Request, db: DbSession, meta: Meta, runtime: Annotated[Runtime, Depends(get_runtime)]
) -> WebhookResult:
    event = request.headers.get("x-github-event")
    delivery = request.headers.get("x-github-delivery")
    if not event or not delivery:
        raise MissingHeaderError("X-GitHub-Event and X-GitHub-Delivery are required.")
    outcome = await sources.handle_webhook(
        db,
        settings=runtime.settings,
        event=event,
        delivery_id=delivery,
        signature=request.headers.get("x-hub-signature-256"),
        body=await request.body(),
        meta=meta,
    )
    builds_started = 0
    if outcome.pushes and runtime.settings.buildkit_addr:
        builds_started = await builds.start_push_builds(
            db, outcome.pushes, settings=runtime.settings, temporal=runtime.temporal, meta=meta
        )
    return WebhookResult(status=outcome.status, builds_started=builds_started)  # type: ignore[arg-type]
