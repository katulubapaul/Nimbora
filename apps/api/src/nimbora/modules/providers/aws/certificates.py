"""Worker only: ACM certificates for custom domains (DNS validation, tagged managed-by=nimbora).

Nimbora never touches DNS. It requests a certificate, shows the validation records ACM returns,
and polls until ACM issues the certificate or gives up.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

# What ACM's FailureReason codes mean for the person adding the domain.
_FAILURES = {
    "CAA_ERROR": "A CAA record on the domain does not allow Amazon to issue certificates. Add "
    '"amazon.com" to it (or remove the CAA record).',
    "DOMAIN_NOT_ALLOWED": "AWS does not issue certificates for this domain.",
    "INVALID_PUBLIC_DOMAIN": "This is not a valid public domain.",
    "DOMAIN_VALIDATION_DENIED": "AWS refused to validate this domain.",
    "ADDITIONAL_VERIFICATION_REQUIRED": "AWS needs extra verification for this domain (contact "
    "AWS Support).",
}


class CertificateError(Exception):
    """Messages are safe to show."""

    def __init__(self, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable


@dataclass(frozen=True, slots=True)
class ValidationRecord:
    hostname: str
    name: str
    type: str
    value: str


@dataclass(frozen=True, slots=True)
class CertificateState:
    status: str  # ACM: PENDING_VALIDATION, ISSUED, FAILED, VALIDATION_TIMED_OUT, ...
    records: list[ValidationRecord] = field(default_factory=list)
    reason: str | None = None
    in_use_by: list[str] = field(default_factory=list)


def _code(exc: ClientError) -> str:
    return str(exc.response.get("Error", {}).get("Code", ""))


def _wrap(exc: Exception, doing: str) -> CertificateError:
    if isinstance(exc, ClientError):
        code = _code(exc)
        if code in ("AccessDeniedException", "AccessDenied"):
            return CertificateError(
                "The AWS role may not manage certificates. Update the CloudFormation stack with "
                "the current template (5b-1 or later), then verify the connection again."
            )
        if code in ("ThrottlingException", "RequestInProgressException"):
            return CertificateError(f"ACM is busy ({doing}). Retrying.", retryable=True)
        if code == "LimitExceededException":
            return CertificateError("The AWS account reached its ACM certificate limit.")
        if code in ("InvalidDomainValidationOptionsException", "InvalidParameterException"):
            return CertificateError("ACM refused these domain names.")
        return CertificateError(f"ACM refused the request ({code or 'error'}).")
    return CertificateError("Nimbora could not reach ACM. Retrying.", retryable=True)


def request(acm: Any, *, hostnames: list[str], token: str, environment_id: uuid.UUID) -> str:
    """Request a DNS-validated certificate. ``token`` makes retries return the same one."""
    try:
        out = acm.request_certificate(
            DomainName=hostnames[0],
            SubjectAlternativeNames=hostnames,
            ValidationMethod="DNS",
            IdempotencyToken=token,
            Options={"CertificateTransparencyLoggingPreference": "ENABLED"},
            Tags=[
                {"Key": "managed-by", "Value": "nimbora"},
                {"Key": "nimbora-environment", "Value": str(environment_id)},
            ],
        )
    except (ClientError, BotoCoreError) as exc:
        raise _wrap(exc, "requesting") from exc
    return str(out["CertificateArn"])


def describe(acm: Any, arn: str) -> CertificateState:
    try:
        cert = acm.describe_certificate(CertificateArn=arn)["Certificate"]
    except ClientError as exc:
        if _code(exc) == "ResourceNotFoundException":
            return CertificateState(status="MISSING", reason="The certificate no longer exists.")
        raise _wrap(exc, "checking") from exc
    except BotoCoreError as exc:
        raise _wrap(exc, "checking") from exc
    records = []
    for option in cert.get("DomainValidationOptions") or []:
        rr = option.get("ResourceRecord")
        if rr:
            records.append(
                ValidationRecord(
                    hostname=str(option["DomainName"]),
                    name=str(rr["Name"]),
                    type=str(rr["Type"]),
                    value=str(rr["Value"]),
                )
            )
    reason = cert.get("FailureReason")
    status = str(cert["Status"])
    message = None
    if status == "VALIDATION_TIMED_OUT":
        message = "ACM did not find the validation records within 72 hours."
    elif reason:
        message = _FAILURES.get(str(reason), f"ACM could not issue the certificate ({reason}).")
    return CertificateState(
        status=status, records=records, reason=message,
        in_use_by=[str(x) for x in cert.get("InUseBy") or []],
    )  # fmt: skip


def delete(acm: Any, arn: str) -> bool:
    """Delete a certificate. True when gone; False while AWS still uses it (retry later)."""
    try:
        acm.delete_certificate(CertificateArn=arn)
    except ClientError as exc:
        code = _code(exc)
        if code == "ResourceNotFoundException":
            return True
        if code == "ResourceInUseException":
            return False
        raise _wrap(exc, "deleting") from exc
    except BotoCoreError as exc:
        raise _wrap(exc, "deleting") from exc
    return True
