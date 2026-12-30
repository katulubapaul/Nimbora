"""Worker only: an environment's secrets in the customer's Secrets Manager, for ECS.

One secret per environment (``nimbora/<environment id>/app``) holds a JSON object of the app's
secret variables, encrypted with the connection's KMS key. Each deployment writes a new version
and its task definition references that exact version, so a task started later from an older
task definition still gets the values it was deployed with.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from nimbora.modules.providers.aws import templates

RECOVERY_DAYS = 7


class AppSecretsError(Exception):
    """Messages are safe to show: they never include values."""


@dataclass(frozen=True, slots=True)
class Written:
    arn: str
    version_id: str

    def value_from(self, key: str) -> str:
        """An ECS ``valueFrom`` for one key of this exact version."""
        return f"{self.arn}:{key}::{self.version_id}"


def _code(exc: ClientError) -> str:
    return str(exc.response.get("Error", {}).get("Code", ""))


def write(
    sm: Any, *, environment_id: uuid.UUID, kms_key_id: str, values: dict[str, str],
    token: str,
) -> Written:  # fmt: skip
    """Store ``values`` as a new version. ``token`` makes retries of one deployment idempotent."""
    name = templates.app_secret_name(environment_id)
    body = json.dumps(values, separators=(",", ":"), sort_keys=True)
    try:
        try:
            current = sm.describe_secret(SecretId=name)
        except ClientError as exc:
            if _code(exc) != "ResourceNotFoundException":
                raise
            current = None
        if current is None:
            out = sm.create_secret(
                Name=name, SecretString=body, ClientRequestToken=token, KmsKeyId=kms_key_id,
                Description="Secret variables of an app deployed by Nimbora.",
                Tags=[
                    {"Key": "managed-by", "Value": "nimbora"},
                    {"Key": "nimbora-environment", "Value": str(environment_id)},
                ],
            )  # fmt: skip
        else:
            if current.get("DeletedDate"):
                # Scheduled for deletion by an earlier destroy: bring it back, then write.
                sm.restore_secret(SecretId=name)
            out = sm.put_secret_value(SecretId=name, SecretString=body, ClientRequestToken=token)
    except ClientError as exc:
        code = _code(exc)
        if code == "ResourceExistsException":
            raise AppSecretsError(
                "The secrets changed while this deployment was retried. Deploy again."
            ) from exc
        if code in ("AccessDeniedException", "AccessDenied"):
            raise AppSecretsError(
                "The AWS role may not write app secrets. Update the CloudFormation stack with "
                "the current template (5a-1 or later), then verify the connection again."
            ) from exc
        raise AppSecretsError(f"Secrets Manager refused the app's secrets ({code}).") from exc
    except BotoCoreError as exc:
        raise AppSecretsError("Nimbora could not reach Secrets Manager. Try again.") from exc
    return Written(arn=str(out["ARN"]), version_id=str(out["VersionId"]))


def schedule_deletion(sm: Any, *, environment_id: uuid.UUID) -> bool:
    """Delete the environment's secret after a recovery window. False if there was none."""
    try:
        sm.delete_secret(
            SecretId=templates.app_secret_name(environment_id),
            RecoveryWindowInDays=RECOVERY_DAYS,
        )
    except ClientError as exc:
        if _code(exc) == "ResourceNotFoundException":
            return False
        if _code(exc) == "InvalidRequestException":  # already scheduled for deletion
            return True
        raise AppSecretsError(
            f"Secrets Manager refused to delete the secret ({_code(exc)})."
        ) from exc
    except BotoCoreError as exc:
        raise AppSecretsError("Nimbora could not reach Secrets Manager.") from exc
    return True
