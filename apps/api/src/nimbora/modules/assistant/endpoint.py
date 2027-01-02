"""An organization's own OpenAI-compatible endpoint (API side): save it sealed, remove it, and
work out which provider an organization's AI requests go to. Only the worker decrypts."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from nimbora.core import crypto
from nimbora.core.config import Settings
from nimbora.core.db import utcnow
from nimbora.core.deps import RequestMeta
from nimbora.core.errors import ForbiddenError, NimboraError, ServiceUnavailableError
from nimbora.modules.assistant.endpoint_rules import check_endpoint_url
from nimbora.modules.assistant.models import OrgAiEndpoint
from nimbora.modules.assistant.schemas import EndpointIn, EndpointOut
from nimbora.modules.audit import service as audit
from nimbora.modules.orgs.schemas import OrgContext
from nimbora.modules.variables import service as keys

_NO_KEY = (
    "The instance operator has not configured NIMBORA_SECRETS_KEY, so an endpoint's API key "
    "cannot be stored."
)
DISABLED = (
    "This organization uses its own AI endpoint, but this instance no longer allows them "
    "(NIMBORA_AI_ORG_ENDPOINTS_ENABLED). Nothing is sent elsewhere instead; remove the endpoint "
    "to use the instance's provider."
)


class InvalidEndpointError(NimboraError):
    status_code = 422
    code = "invalid-endpoint"
    title = "Invalid AI endpoint"


def associated_data(org_id: uuid.UUID, field: str) -> bytes:
    return f"nimbora-ai-endpoint:{org_id}:{field}".encode()


@dataclass(frozen=True, slots=True)
class Effective:
    problem: str | None  # why AI cannot be used, or None
    provider: str | None
    model: str | None
    source: str  # "instance" or "organization"


def _instance_model(settings: Settings) -> str | None:
    if settings.ai_provider == "bedrock":
        return settings.ai_bedrock_model_id
    if settings.ai_provider == "openai":
        return settings.ai_openai_model
    return None


async def effective(db: AsyncSession, settings: Settings, org_id: uuid.UUID) -> Effective:
    """Where this organization's AI requests go. An organization endpoint, once set, is the
    only destination: if the instance stops allowing it, requests fail instead of silently
    going to the instance's provider."""
    row = await db.get(OrgAiEndpoint, org_id)
    if row is not None:
        if not settings.ai_org_endpoints_enabled:
            return Effective(DISABLED, None, None, "organization")
        return Effective(None, "openai", row.model, "organization")
    problem = settings.ai_configured
    if problem:
        return Effective(problem, None, None, "instance")
    return Effective(None, settings.ai_provider, _instance_model(settings), "instance")


def _out(row: OrgAiEndpoint | None, settings: Settings) -> EndpointOut:
    return EndpointOut(
        allowed=settings.ai_org_endpoints_enabled,
        private_networks=settings.ai_org_endpoints_allow_private_networks,
        configured=row is not None, host=row.host if row else None,
        model=row.model if row else None, has_key=bool(row and row.key_ciphertext),
        updated_at=row.updated_at if row else None,
    )  # fmt: skip


async def get(db: AsyncSession, ctx: OrgContext, settings: Settings) -> EndpointOut:
    return _out(await db.get(OrgAiEndpoint, ctx.org_id), settings)


async def put(
    db: AsyncSession, ctx: OrgContext, body: EndpointIn, *, settings: Settings,
    meta: RequestMeta,
) -> EndpointOut:  # fmt: skip
    if not ctx.principal.is_session:
        raise ForbiddenError("Setting where AI requests go needs a signed-in person.")
    if not settings.ai_org_endpoints_enabled:
        raise ForbiddenError("This instance does not allow organizations' own AI endpoints.")
    allow_private = settings.ai_org_endpoints_allow_private_networks
    try:
        _, host, _ = check_endpoint_url(body.base_url, allow_private=allow_private)
    except ValueError as exc:
        raise InvalidEndpointError(str(exc)) from exc
    kek = keys.kek(settings)
    if kek is None:
        raise ServiceUnavailableError(_NO_KEY)
    try:
        data_key = await keys.data_key(db, ctx.org_id, kek, create=True)
    except crypto.CryptoError as exc:
        raise ServiceUnavailableError(str(exc)) from exc
    row = await db.get(OrgAiEndpoint, ctx.org_id)
    created = row is None
    if row is None:
        row = OrgAiEndpoint(org_id=ctx.org_id)
        db.add(row)
    row.host, row.model = host, body.model
    row.url_ciphertext = crypto.seal(
        data_key, body.base_url.rstrip("/").encode(), associated_data(ctx.org_id, "url")
    )
    if body.api_key is not None:  # omitted: keep the stored key; "" removes it
        row.key_ciphertext = (
            crypto.seal(data_key, body.api_key.encode(), associated_data(ctx.org_id, "key"))
            if body.api_key
            else None
        )
    row.updated_by_user_id, row.updated_at = ctx.principal.user_id, utcnow()
    await db.flush()
    audit.record(
        db, meta=meta, actor=ctx.principal.actor(), action="ai.endpoint.set", org_id=ctx.org_id,
        target_type="organization", target_id=ctx.org_id,
        metadata={"host": host, "model": body.model, "created": created,
                  "key_changed": body.api_key is not None},  # never the URL path or key
    )  # fmt: skip
    return _out(row, settings)


async def delete(db: AsyncSession, ctx: OrgContext, *, meta: RequestMeta) -> None:
    row = await db.get(OrgAiEndpoint, ctx.org_id)
    if row is not None:
        host = row.host
        await db.delete(row)
        await db.flush()
        audit.record(
            db, meta=meta, actor=ctx.principal.actor(), action="ai.endpoint.delete",
            org_id=ctx.org_id, target_type="organization", target_id=ctx.org_id,
            metadata={"host": host},
        )  # fmt: skip
