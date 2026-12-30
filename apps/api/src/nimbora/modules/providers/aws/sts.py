"""Verify a connection through STS. Synchronous (boto3); call from a worker thread.

Session credentials exist only inside ``verify`` and are never logged or returned.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError

from nimbora.core.config import Settings
from nimbora.modules.providers.aws.templates import account_of

if TYPE_CHECKING:
    from mypy_boto3_iam import IAMClient
    from mypy_boto3_s3 import S3Client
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
    state_bucket_ok: bool  # the 4b+ template's state bucket exists and the role can list it
    execution_role_ok: bool  # the 4c+ template's ECS task execution role exists
    secrets_key_ok: bool = False  # the 4d+ template's KMS key for database passwords exists
    template_tag: str | None = None  # 4e+: the role's own nimbora-template tag


@dataclass(frozen=True, slots=True)
class SessionCredentials:
    """Short-lived credentials for one job. Never stored, logged, or returned to the API."""

    access_key_id: str
    secret_access_key: str
    session_token: str

    def __repr__(self) -> str:
        return "SessionCredentials(<redacted>)"


def _sts(
    settings: Settings,
    access_key: str | None = None,
    secret_key: str | None = None,
    session_token: str | None = None,
) -> STSClient:
    return boto3.session.Session().client(
        "sts",
        region_name=settings.aws_sts_region,
        endpoint_url=settings.aws_endpoint_url,
        verify=str(settings.aws_ca_bundle) if settings.aws_ca_bundle else None,
        config=_CONFIG,
        aws_access_key_id=access_key,
        aws_secret_access_key=secret_key,
        aws_session_token=session_token,
    )


def _s3(settings: Settings, region: str, creds: SessionCredentials) -> S3Client:
    return boto3.session.Session().client(
        "s3",
        region_name=region,
        endpoint_url=settings.aws_endpoint_url,
        verify=str(settings.aws_ca_bundle) if settings.aws_ca_bundle else None,
        config=Config(
            connect_timeout=5,
            read_timeout=15,
            retries={"max_attempts": 3, "mode": "standard"},
            s3={"addressing_style": "path"} if settings.aws_endpoint_url else None,
        ),
        aws_access_key_id=creds.access_key_id,
        aws_secret_access_key=creds.secret_access_key,
        aws_session_token=creds.session_token,
    )


def client(settings: Settings, service: str, region: str, creds: SessionCredentials) -> Any:
    """A boto3 client for one job's session (the endpoint override applies to every service)."""
    return boto3.session.Session().client(
        service,  # type: ignore[call-overload]
        region_name=region,
        endpoint_url=settings.aws_endpoint_url,
        verify=str(settings.aws_ca_bundle) if settings.aws_ca_bundle else None,
        config=Config(
            connect_timeout=5, read_timeout=30, retries={"max_attempts": 5, "mode": "standard"}
        ),
        aws_access_key_id=creds.access_key_id,
        aws_secret_access_key=creds.secret_access_key,
        aws_session_token=creds.session_token,
    )


def _execution_role_exists(settings: Settings, creds: SessionCredentials, name: str) -> bool:
    iam: IAMClient = client(settings, "iam", "us-east-1", creds)
    try:
        iam.get_role(RoleName=name)
    except (ClientError, BotoCoreError):
        return False
    return True


def _own_template_tag(settings: Settings, creds: SessionCredentials, role_arn: str) -> str | None:
    """4e+ roles may read their own tags; older ones get AccessDenied (then None)."""
    iam = client(settings, "iam", "us-east-1", creds)
    try:
        tags = iam.list_role_tags(RoleName=role_arn.rsplit("/", 1)[1]).get("Tags", [])
    except (ClientError, BotoCoreError):
        return None
    return next((t["Value"] for t in tags if t.get("Key") == "nimbora-template"), None)


def _key_exists(settings: Settings, creds: SessionCredentials, alias: str, region: str) -> bool:
    kms = client(settings, "kms", region, creds)
    try:
        kms.describe_key(KeyId=alias)
    except (ClientError, BotoCoreError):
        return False
    return True


def _bucket_reachable(
    settings: Settings, creds: SessionCredentials, bucket: str, region: str
) -> bool:
    try:
        _s3(settings, region, creds).head_bucket(Bucket=bucket)
    except (ClientError, BotoCoreError):
        return False
    return True


def _code(exc: ClientError) -> str:
    return str(exc.response.get("Error", {}).get("Code", ""))


def assume(
    settings: Settings, *, role_arn: str, external_id: str, session_name: str, seconds: int = 3600
) -> SessionCredentials:
    """A session for one job (OpenTofu runs use the 1-hour maximum of the template's role)."""
    try:
        creds = _sts(settings).assume_role(
            RoleArn=role_arn,
            RoleSessionName=session_name,
            ExternalId=external_id,
            DurationSeconds=seconds,
        )["Credentials"]
    except NoCredentialsError as exc:
        raise VerificationError(
            "This Nimbora instance has no AWS credentials on its worker."
        ) from exc
    except ClientError as exc:
        if _code(exc) in ("AccessDenied", "AccessDeniedException", "InvalidClientTokenId"):
            raise VerificationError(
                "Nimbora could not assume the connection's role. Verify the connection again."
            ) from exc
        raise TransientError(f"STS error {_code(exc) or 'unknown'}") from exc
    except BotoCoreError as exc:
        raise TransientError(type(exc).__name__) from exc
    return SessionCredentials(creds["AccessKeyId"], creds["SecretAccessKey"], creds["SessionToken"])


def verify(
    settings: Settings,
    *,
    role_arn: str,
    external_id: str,
    session_name: str,
    state_bucket: str,
    execution_role: str,
    region: str,
    secrets_key_alias: str = "",
) -> Verified:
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
    job = SessionCredentials(creds["AccessKeyId"], creds["SecretAccessKey"], creds["SessionToken"])
    bucket_ok = _bucket_reachable(settings, job, state_bucket, region)
    role_ok = bucket_ok and _execution_role_exists(settings, job, execution_role)
    key_ok = (
        role_ok
        and bool(secrets_key_alias)
        and _key_exists(settings, job, secrets_key_alias, region)
    )
    tag = _own_template_tag(settings, job, role_arn)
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
            return Verified(
                account_id=expected_account,
                assumed_arn=str(identity.get("Arn")),
                state_bucket_ok=bucket_ok,
                execution_role_ok=role_ok,
                secrets_key_ok=key_ok,
                template_tag=tag,
            )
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
