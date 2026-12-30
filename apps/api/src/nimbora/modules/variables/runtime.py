"""Worker only: the decrypted variables of an environment, for a deployment.

Never imported by the API side (import-linter contract).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from nimbora.core import crypto
from nimbora.core.config import Settings
from nimbora.modules.variables.models import EnvironmentVariable
from nimbora.modules.variables.service import associated_data, data_key, kek


class VariablesUnavailableError(Exception):
    """Messages are safe to show."""


@dataclass(frozen=True, slots=True)
class ResolvedVariables:
    plain: dict[str, str]
    secrets: dict[str, str]

    def all(self) -> dict[str, str]:
        return {**self.plain, **self.secrets}

    def __repr__(self) -> str:
        return (
            f"ResolvedVariables(plain={sorted(self.plain)}, secrets=<{len(self.secrets)} redacted>)"
        )


async def resolve(
    db: AsyncSession, settings: Settings, org_id: uuid.UUID, environment_id: uuid.UUID
) -> ResolvedVariables:
    rows = (
        (
            await db.execute(
                select(EnvironmentVariable).where(
                    EnvironmentVariable.org_id == org_id,
                    EnvironmentVariable.environment_id == environment_id,
                )
            )
        )
        .scalars()
        .all()
    )
    plain = {r.name: r.value or "" for r in rows if not r.secret}
    sealed = [r for r in rows if r.secret]
    secrets: dict[str, str] = {}
    if sealed:
        k = kek(settings)
        if k is None:
            raise VariablesUnavailableError(
                "This environment has secrets, but NIMBORA_SECRETS_KEY is not set on the worker."
            )
        try:
            key = await data_key(db, org_id, k, create=False)
            for r in sealed:
                secrets[r.name] = crypto.open_(
                    key, r.ciphertext or b"", associated_data(org_id, environment_id, r.name)
                ).decode()
        except crypto.CryptoError as exc:
            raise VariablesUnavailableError(f"Secrets could not be decrypted: {exc}") from exc
    return ResolvedVariables(plain=plain, secrets=secrets)
