"""Verify a connection through STS. Synchronous (boto3); call from a worker thread.

Session credentials exist only inside ``verify`` and are never logged or returned.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError

from nimbora.core.config import Settings
from nimbora.modules.providers.aws.templates import account_of

if TYPE_CHECKING:
    from mypy_boto3_sts import STSClient

_CONFIG = Config(
    connect_timeout=5, read_timeout=15, retries={"max_attempts": 3, "mode": "standard"}
)
SESSION_SECONDS = 900  # the STS minimum


class VerificationError(Exception):
    """A definite answer the connection owner can act on. Messages are safe to show."""


class TransientError(Exception):
    """AWS could not be reached or throttled us; worth retrying."""


@dataclass(frozen=True, slots=True)
class Verified:
    account_id: str
    assumed_arn: str


def _sts(
    settings: Settings,
    access_key: str | None = None,
    secret_key: str | None = None,
    session_token: str | None = None,
) -> STSClient:
    return boto3.session.Session().client(
        "sts",
        region_name=settings.aws_sts_region,
        endpoint_url=settings.aws_sts_endpoint_url,
        config=_CONFIG,
        aws_access_key_id=access_key,
        aws_secret_access_key=secret_key,
        aws_session_token=session_token,
    )


def _code(exc: ClientError) -> str:
    return str(exc.response.get("Error", {}).get("Code", ""))


def verify(settings: Settings, *, role_arn: str, external_id: str, session_name: str) -> Verified:
    expected_account = account_of(role_arn)
    sts = _sts(settings)
    try:
        assumed = sts.assume_role(
            RoleArn=role_arn,
            RoleSessionName=session_name,
            ExternalId=external_id,
            DurationSeconds=SESSION_SECONDS,
        )
    except NoCredentialsError as exc:
        raise VerificationError(
            "This Nimbora instance has no AWS credentials on its worker. Ask the operator."
        ) from exc
    except ClientError as exc:
        if _code(exc) in ("AccessDenied", "AccessDeniedException", "InvalidClientTokenId"):
            raise VerificationError(
                "Nimbora could not assume the role. Check that the stack finished, the role ARN "
                "is correct, and the trust policy allows Nimbora with this external ID."
            ) from exc
        raise TransientError(f"STS error {_code(exc) or 'unknown'}") from exc
    except BotoCoreError as exc:
        raise TransientError(type(exc).__name__) from exc

    creds = assumed["Credentials"]
    session = _sts(settings, creds["AccessKeyId"], creds["SecretAccessKey"], creds["SessionToken"])
    try:
        identity = session.get_caller_identity()
    except (ClientError, BotoCoreError) as exc:
        raise TransientError("GetCallerIdentity failed") from exc
    del creds, session
    if identity.get("Account") != expected_account:
        raise VerificationError(
            "The role belongs to a different AWS account than its ARN says. Check the ARN."
        )

    # Confused-deputy check: the role must refuse Nimbora when the external ID is missing.
    try:
        open_role = sts.assume_role(
            RoleArn=role_arn,
            RoleSessionName=f"{session_name}-probe",
            DurationSeconds=SESSION_SECONDS,
        )
    except ClientError as exc:
        if _code(exc) in ("AccessDenied", "AccessDeniedException"):
            return Verified(account_id=expected_account, assumed_arn=str(identity.get("Arn")))
        raise TransientError(f"STS error {_code(exc) or 'unknown'}") from exc
    except BotoCoreError as exc:
        raise TransientError(type(exc).__name__) from exc
    del open_role
    raise VerificationError(
        "The role can be assumed without the external ID, so another Nimbora customer could be "
        "tricked into using it. Add the condition "
        '"StringEquals": {"sts:ExternalId": "<your external ID>"} to the trust policy '
        "(the provided template does this)."
    )
