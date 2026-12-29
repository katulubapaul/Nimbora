"""What the customer creates in their AWS account: an IAM role Nimbora can assume.

Everything here is generated from validated values (a principal ARN from instance settings, an
external ID Nimbora generated, a connection ID), never from user text.
"""

from __future__ import annotations

import re
import uuid
from typing import Any

ROLE_ARN = re.compile(
    r"^arn:aws:iam::(?P<account>[0-9]{12}):role/(?:[A-Za-z0-9+=,.@_-]+/)*[A-Za-z0-9+=,.@_-]{1,64}$"
)
TEMPLATE_VERSION = "4a-1"  # bump when the role's permissions change (later increments)


def account_of(role_arn: str) -> str:
    match = ROLE_ARN.fullmatch(role_arn)
    if match is None:
        raise ValueError(
            "Use an IAM role ARN like arn:aws:iam::123456789012:role/NimboraAccess-abc."
        )
    return match.group("account")


def role_name(connection_id: uuid.UUID) -> str:
    return f"NimboraAccess-{connection_id.hex[:12]}"


def stack_name(connection_id: uuid.UUID) -> str:
    return f"nimbora-access-{connection_id.hex[:12]}"


def trust_policy(principal_arn: str, external_id: str) -> dict[str, Any]:
    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Sid": "NimboraAssumeRole",
                "Effect": "Allow",
                "Principal": {"AWS": principal_arn},
                "Action": "sts:AssumeRole",
                "Condition": {"StringEquals": {"sts:ExternalId": external_id}},
            }
        ],
    }


def cloudformation_template(
    principal_arn: str, external_id: str, connection_id: uuid.UUID
) -> dict[str, Any]:
    """A role with the trust policy and, in Phase 4a, no permissions at all."""
    return {
        "AWSTemplateFormatVersion": "2010-09-09",
        "Description": (
            f"Lets Nimbora assume a role in this account (template {TEMPLATE_VERSION}). "
            "Grants no permissions yet."
        ),
        "Resources": {
            "NimboraAccessRole": {
                "Type": "AWS::IAM::Role",
                "Properties": {
                    "RoleName": role_name(connection_id),
                    "Description": "Assumed by Nimbora with an external ID.",
                    "MaxSessionDuration": 3600,
                    "AssumeRolePolicyDocument": trust_policy(principal_arn, external_id),
                    "Tags": [
                        {"Key": "managed-by", "Value": "nimbora"},
                        {"Key": "nimbora-template", "Value": TEMPLATE_VERSION},
                    ],
                },
            }
        },
        "Outputs": {
            "RoleArn": {
                "Description": "Paste this into Nimbora.",
                "Value": {"Fn::GetAtt": ["NimboraAccessRole", "Arn"]},
            }
        },
    }


def deploy_commands(connection_id: uuid.UUID, region: str) -> list[str]:
    stack = stack_name(connection_id)
    return [
        f"aws cloudformation deploy --region {region} --stack-name {stack} "
        "--template-file nimbora-access.json --capabilities CAPABILITY_NAMED_IAM",
        f"aws cloudformation describe-stacks --region {region} --stack-name {stack} "
        "--query \"Stacks[0].Outputs[?OutputKey=='RoleArn'].OutputValue\" --output text",
    ]
