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
TEMPLATE_VERSIONS = ("4a-1", "4b-1")  # oldest first
INFRA_MIN_VERSION = "4b-1"  # roles older than this cannot run OpenTofu plans
TEMPLATE_VERSION = TEMPLATE_VERSIONS[-1]


def supports_infra(version: str | None) -> bool:
    if version not in TEMPLATE_VERSIONS:
        return False
    return TEMPLATE_VERSIONS.index(version) >= TEMPLATE_VERSIONS.index(
        INFRA_MIN_VERSION
    )  # bump when the role's permissions change (later increments)


MANAGED_TAG = {"aws:ResourceTag/managed-by": "nimbora"}
REQUEST_TAG = {"aws:RequestTag/managed-by": "nimbora"}

# Network resources Nimbora creates (always tagged managed-by=nimbora by the provider's
# default_tags) and may later change or delete (only while they carry that tag).
_EC2_CREATE = [
    "ec2:CreateVpc",
    "ec2:CreateSubnet",
    "ec2:CreateInternetGateway",
    "ec2:CreateRouteTable",
]
_EC2_MANAGE = [
    "ec2:DeleteVpc",
    "ec2:ModifyVpcAttribute",
    "ec2:DeleteSubnet",
    "ec2:ModifySubnetAttribute",
    "ec2:AttachInternetGateway",
    "ec2:DetachInternetGateway",
    "ec2:DeleteInternetGateway",
    "ec2:CreateRoute",
    "ec2:ReplaceRoute",
    "ec2:DeleteRoute",
    "ec2:AssociateRouteTable",
    "ec2:DisassociateRouteTable",
    "ec2:DeleteRouteTable",
    "ec2:CreateTags",
    "ec2:DeleteTags",
]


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


def state_bucket_name(account_id: str, connection_id: uuid.UUID) -> str:
    return f"nimbora-state-{account_id}-{connection_id.hex[:12]}"


def _state_policy(bucket_arn: Any) -> dict[str, Any]:
    objects = {"Fn::Sub": ["${Arn}/*", {"Arn": bucket_arn}]}
    return {
        "PolicyName": "nimbora-state",
        "PolicyDocument": {
            "Version": "2012-10-17",
            "Statement": [
                {"Effect": "Allow", "Action": ["s3:ListBucket"], "Resource": bucket_arn},
                {
                    "Effect": "Allow",
                    "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"],
                    "Resource": objects,
                },
            ],
        },
    }


def _network_policy() -> dict[str, Any]:
    return {
        "PolicyName": "nimbora-network",
        "PolicyDocument": {
            "Version": "2012-10-17",
            "Statement": [
                {"Sid": "Read", "Effect": "Allow", "Action": ["ec2:Describe*"], "Resource": "*"},
                {
                    "Sid": "CreateTagged",
                    "Effect": "Allow",
                    "Action": _EC2_CREATE,
                    "Resource": "*",
                    "Condition": {"StringEquals": REQUEST_TAG},
                },
                {
                    "Sid": "TagOnCreate",
                    "Effect": "Allow",
                    "Action": ["ec2:CreateTags"],
                    "Resource": "*",
                    "Condition": {"StringEquals": {"ec2:CreateAction": _EC2_CREATE}},
                },
                {
                    "Sid": "ManageTagged",
                    "Effect": "Allow",
                    "Action": _EC2_MANAGE,
                    "Resource": "*",
                    "Condition": {"StringEquals": MANAGED_TAG},
                },
            ],
        },
    }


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
    """The role Nimbora assumes, plus the bucket that holds OpenTofu state (Phase 4b)."""
    bucket_arn = {"Fn::GetAtt": ["StateBucket", "Arn"]}
    return {
        "AWSTemplateFormatVersion": "2010-09-09",
        "Description": (
            f"Lets Nimbora assume a role in this account (template {TEMPLATE_VERSION}): "
            "OpenTofu state bucket and network management for resources tagged managed-by=nimbora."
        ),
        "Resources": {
            "StateBucket": {
                "Type": "AWS::S3::Bucket",
                # Keep state even if the stack is deleted: losing it would orphan resources.
                "DeletionPolicy": "Retain",
                "UpdateReplacePolicy": "Retain",
                "Properties": {
                    "BucketName": {
                        "Fn::Sub": f"nimbora-state-${{AWS::AccountId}}-{connection_id.hex[:12]}"
                    },
                    "VersioningConfiguration": {"Status": "Enabled"},
                    "BucketEncryption": {
                        "ServerSideEncryptionConfiguration": [
                            {"ServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}}
                        ]
                    },
                    "PublicAccessBlockConfiguration": {
                        "BlockPublicAcls": True,
                        "BlockPublicPolicy": True,
                        "IgnorePublicAcls": True,
                        "RestrictPublicBuckets": True,
                    },
                    "OwnershipControls": {"Rules": [{"ObjectOwnership": "BucketOwnerEnforced"}]},
                    "Tags": [{"Key": "managed-by", "Value": "nimbora"}],
                },
            },
            "StateBucketPolicy": {
                "Type": "AWS::S3::BucketPolicy",
                "Properties": {
                    "Bucket": {"Ref": "StateBucket"},
                    "PolicyDocument": {
                        "Version": "2012-10-17",
                        "Statement": [
                            {
                                "Sid": "TlsOnly",
                                "Effect": "Deny",
                                "Principal": "*",
                                "Action": "s3:*",
                                "Resource": [
                                    bucket_arn,
                                    {"Fn::Sub": ["${Arn}/*", {"Arn": bucket_arn}]},
                                ],
                                "Condition": {"Bool": {"aws:SecureTransport": "false"}},
                            }
                        ],
                    },
                },
            },
            "NimboraAccessRole": {
                "Type": "AWS::IAM::Role",
                "Properties": {
                    "RoleName": role_name(connection_id),
                    "Description": "Assumed by Nimbora with an external ID.",
                    "MaxSessionDuration": 3600,
                    "AssumeRolePolicyDocument": trust_policy(principal_arn, external_id),
                    "Policies": [_state_policy(bucket_arn), _network_policy()],
                    "Tags": [
                        {"Key": "managed-by", "Value": "nimbora"},
                        {"Key": "nimbora-template", "Value": TEMPLATE_VERSION},
                    ],
                },
            },
        },
        "Outputs": {
            "RoleArn": {
                "Description": "Paste this into Nimbora.",
                "Value": {"Fn::GetAtt": ["NimboraAccessRole", "Arn"]},
            },
            "StateBucket": {"Value": {"Ref": "StateBucket"}},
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
