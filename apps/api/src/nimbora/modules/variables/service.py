"""Variables. The API encrypts; only the worker decrypts (see ``runtime.py``)."""

from __future__ import annotations

import uuid

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from nimbora.core import crypto
from nimbora.core.config import Settings
from nimbora.core.deps import RequestMeta
from nimbora.core.env_names import DATABASE_NAMES, MAX_TOTAL_BYTES, MAX_VARIABLES
from nimbora.core.errors import ConflictError, NotFoundError, ServiceUnavailableError
from nimbora.modules.audit import service as audit
from nimbora.modules.infra import service as infra
from nimbora.modules.orgs.schemas import OrgContext
from nimbora.modules.projects import service as projects
from nimbora.modules.variables.models import EnvironmentVariable, OrgDataKey
from nimbora.modules.variables.schemas import (
    VariableIn,
    VariableOut,
    VariablesOut,
    check_name,
)

_NO_KEY = (
    "The instance operator has not configured NIMBORA_SECRETS_KEY, so secrets cannot be stored. "
    "Plain variables still work."
)


def kek(settings: Settings) -> crypto.Kek | None:
    if settings.secrets_key is None:
        return None
    return crypto.Kek(crypto.parse_key(settings.secrets_key.get_secret_value()))


def associated_data(org_id: uuid.UUID, environment_id: uuid.UUID, name: str) -> bytes:
    return f"nimbora-variable:{org_id}:{environment_id}:{name}".encode()


async def data_key(db: AsyncSession, org_id: uuid.UUID, k: crypto.Kek, *, create: bool) -> bytes:
    row = await db.get(OrgDataKey, org_id)
    if row is None:
        if not create:
            raise crypto.CryptoError("This organization has no data key yet.")
        key = crypto.generate_key()
        db.add(OrgDataKey(org_id=org_id, kek_id=k.id, wrapped_key=k.wrap(key, str(org_id))))
        await db.flush()
        return key
    if row.kek_id != k.id:
        raise crypto.CryptoError(
            "Secrets were encrypted with a different NIMBORA_SECRETS_KEY than the one configured."
        )
    return k.unwrap(row.wrapped_key, str(org_id))


async def _env(db: AsyncSession, ctx: OrgContext, project_slug: str, env_name: str):  # type: ignore[no-untyped-def]
    project = await projects.get_project(db, ctx, project_slug)
    return project, await projects.get_environment_row(db, ctx, project, env_name)


def _out(v: EnvironmentVariable) -> VariableOut:
    return VariableOut(
        name=v.name, secret=v.secret, value=None if v.secret else v.value, updated_at=v.updated_at
    )


async def list_variables(
    db: AsyncSession, ctx: OrgContext, *, project_slug: str, env_name: str, settings: Settings,
    needed: list[str],
) -> VariablesOut:  # fmt: skip
    _, env = await _env(db, ctx, project_slug, env_name)
    rows = (
        (
            await db.execute(
                select(EnvironmentVariable)
                .where(
                    EnvironmentVariable.org_id == ctx.org_id,
                    EnvironmentVariable.environment_id == env.id,
                )
                .order_by(EnvironmentVariable.name)
            )
        )
        .scalars()
        .all()
    )
    have = {r.name for r in rows}
    return VariablesOut(
        variables=[_out(r) for r in rows],
        secrets_enabled=settings.secrets_key is not None,
        needed=[n for n in needed if n not in have],
    )


async def current(
    db: AsyncSession, org_id: uuid.UUID, environment_id: uuid.UUID, name: str
) -> tuple[bool, str | None] | None:
    """(secret, plain value) of one variable, or None. Never decrypts."""
    row = (
        await db.execute(
            select(EnvironmentVariable.secret, EnvironmentVariable.value).where(
                EnvironmentVariable.org_id == org_id,
                EnvironmentVariable.environment_id == environment_id,
                EnvironmentVariable.name == name,
            )
        )
    ).one_or_none()
    return (bool(row[0]), None if row[0] else row[1]) if row else None


async def set_variable(
    db: AsyncSession, ctx: OrgContext, *, project_slug: str, env_name: str, name: str,
    body: VariableIn, settings: Settings, meta: RequestMeta,
) -> VariableOut:  # fmt: skip
    check_name(name)
    project, env = await _env(db, ctx, project_slug, env_name)
    await projects.lock_environment(db, ctx, env.id)
    if name in DATABASE_NAMES and await infra.has_database(db, ctx.org_id, env.id):
        raise ConflictError(f"{name} is set by Nimbora for this environment's database.")
    row = (
        await db.execute(
            select(EnvironmentVariable).where(
                EnvironmentVariable.org_id == ctx.org_id,
                EnvironmentVariable.environment_id == env.id,
                EnvironmentVariable.name == name,
            )
        )
    ).scalar_one_or_none()
    stats = (
        await db.execute(
            select(
                func.count(),
                func.coalesce(
                    func.sum(func.octet_length(func.coalesce(EnvironmentVariable.value, ""))
                             + func.coalesce(func.octet_length(EnvironmentVariable.ciphertext), 0)),
                    0,
                ),
            ).where(
                EnvironmentVariable.org_id == ctx.org_id,
                EnvironmentVariable.environment_id == env.id,
                EnvironmentVariable.name != name,
            )
        )
    ).one()  # fmt: skip
    if row is None and int(stats[0]) >= MAX_VARIABLES:
        raise ConflictError(f"An environment can have at most {MAX_VARIABLES} variables.")
    if int(stats[1]) + len(body.value.encode()) > MAX_TOTAL_BYTES:
        raise ConflictError("An environment's variables can total at most 64 KiB.")
    value: str | None = body.value
    ciphertext: bytes | None = None
    if body.secret:  # encrypt before touching the row, so no flush sees it half-written
        k = kek(settings)
        if k is None:
            raise ServiceUnavailableError(_NO_KEY)
        try:
            key = await data_key(db, ctx.org_id, k, create=True)
        except crypto.CryptoError as exc:
            raise ServiceUnavailableError(str(exc)) from exc
        value = None
        ciphertext = crypto.seal(
            key, body.value.encode(), associated_data(ctx.org_id, env.id, name)
        )
    if row is None:
        row = EnvironmentVariable(
            org_id=ctx.org_id, project_id=project.id, environment_id=env.id, name=name
        )
        db.add(row)
    row.secret, row.value, row.ciphertext = body.secret, value, ciphertext
    row.updated_by_user_id = ctx.principal.user_id
    await db.flush()
    audit.record(
        db, meta=meta, actor=ctx.principal.actor(), action="variable.set", org_id=ctx.org_id,
        target_type="environment", target_id=env.id,
        metadata={"name": name, "secret": body.secret},  # never the value
    )  # fmt: skip
    out = _out(row)
    await db.commit()
    return out


async def delete_variable(
    db: AsyncSession, ctx: OrgContext, *, project_slug: str, env_name: str, name: str,
    meta: RequestMeta,
) -> None:  # fmt: skip
    _, env = await _env(db, ctx, project_slug, env_name)
    result = await db.execute(
        delete(EnvironmentVariable).where(
            EnvironmentVariable.org_id == ctx.org_id,
            EnvironmentVariable.environment_id == env.id,
            EnvironmentVariable.name == name,
        )
    )
    if not result.rowcount:  # type: ignore[attr-defined]
        raise NotFoundError("No variable with that name.")
    audit.record(
        db, meta=meta, actor=ctx.principal.actor(), action="variable.delete", org_id=ctx.org_id,
        target_type="environment", target_id=env.id, metadata={"name": name},
    )  # fmt: skip
    await db.commit()
