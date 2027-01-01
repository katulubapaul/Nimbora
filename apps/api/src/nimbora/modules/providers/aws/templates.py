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
# Bump when the role's permissions change; verification records which version a role has.
TEMPLATE_VERSIONS = (
    "4a-1",
    "4b-1",
    "4c-1",
    "4d-1",
    "4e-1",
    "5a-1",
    "5b-1",
    "5c-1",
    "5f-1",
)  # oldest first
INFRA_MIN_VERSION = "4b-1"  # roles older than this cannot run OpenTofu plans
ECS_MIN_VERSION = "4c-1"  # roles older than this cannot run apps on ECS
DATABASE_MIN_VERSION = "4d-1"  # roles older than this cannot create databases
SITES_MIN_VERSION = "4e-1"  # roles older than this cannot host static sites
APP_SECRETS_MIN_VERSION = "5a-1"  # roles older than this cannot give apps on ECS secrets
DOMAINS_MIN_VERSION = "5b-1"  # roles older than this cannot request certificates
METRICS_MIN_VERSION = "5c-1"  # roles older than this cannot read CloudWatch metrics
COSTS_MIN_VERSION = "5f-1"  # roles older than this cannot read Cost Explorer
TEMPLATE_VERSION = TEMPLATE_VERSIONS[-1]


def _at_least(version: str | None, minimum: str) -> bool:
    if version not in TEMPLATE_VERSIONS:
        return False
    return TEMPLATE_VERSIONS.index(version) >= TEMPLATE_VERSIONS.index(minimum)


def supports_infra(version: str | None) -> bool:
    return _at_least(version, INFRA_MIN_VERSION)


def supports_ecs(version: str | None) -> bool:
    return _at_least(version, ECS_MIN_VERSION)


def supports_databases(version: str | None) -> bool:
    return _at_least(version, DATABASE_MIN_VERSION)


def supports_sites(version: str | None) -> bool:
    return _at_least(version, SITES_MIN_VERSION)


def supports_app_secrets(version: str | None) -> bool:
    return _at_least(version, APP_SECRETS_MIN_VERSION)


def supports_domains(version: str | None) -> bool:
    return _at_least(version, DOMAINS_MIN_VERSION)


def supports_metrics(version: str | None) -> bool:
    return _at_least(version, METRICS_MIN_VERSION)


def supports_costs(version: str | None) -> bool:
    return _at_least(version, COSTS_MIN_VERSION)


def app_secret_name(environment_id: uuid.UUID) -> str:
    """The Secrets Manager secret holding an environment's secret variables (template 5a+)."""
    return f"nimbora/{environment_id}/app"


def site_bucket_name(account_id: str, environment_id: uuid.UUID) -> str:
    return f"nimbora-site-{account_id}-{environment_id.hex[:12]}"


def role_name_of(role_arn: str) -> str:
    return role_arn.rsplit("/", 1)[1]


def secrets_key_alias(connection_id: uuid.UUID) -> str:
    """KMS key that encrypts database passwords. Only Nimbora's task execution role can use it
    to decrypt, so apps can read only the passwords of databases Nimbora created."""
    return f"alias/nimbora-secrets-{connection_id.hex[:12]}"


MANAGED_TAG = {"aws:ResourceTag/managed-by": "nimbora"}
REQUEST_TAG = {"aws:RequestTag/managed-by": "nimbora"}

# Network resources Nimbora creates (always tagged managed-by=nimbora by the provider's
# default_tags) and may later change or delete (only while they carry that tag).
_EC2_CREATE = [
    "ec2:CreateVpc",
    "ec2:CreateSubnet",
    "ec2:CreateInternetGateway",
    "ec2:CreateRouteTable",
    "ec2:CreateSecurityGroup",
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
    "ec2:AuthorizeSecurityGroupIngress",
    "ec2:AuthorizeSecurityGroupEgress",
    "ec2:RevokeSecurityGroupIngress",
    "ec2:RevokeSecurityGroupEgress",
    "ec2:ModifySecurityGroupRules",
    "ec2:UpdateSecurityGroupRuleDescriptionsIngress",
    "ec2:UpdateSecurityGroupRuleDescriptionsEgress",
    "ec2:DeleteSecurityGroup",
]


def execution_role_name(connection_id: uuid.UUID) -> str:
    return f"NimboraTaskExecution-{connection_id.hex[:12]}"


def execution_role_arn(account_id: str, connection_id: uuid.UUID) -> str:
    return f"arn:aws:iam::{account_id}:role/{execution_role_name(connection_id)}"


def _arn(service: str, resource: str, region: str = "*") -> dict[str, Any]:
    return {"Fn::Sub": f"arn:${{AWS::Partition}}:{service}:{region}:${{AWS::AccountId}}:{resource}"}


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
                    # Creating a subnet, route table, or security group also authorizes against
                    # the parent VPC: allow that only for VPCs Nimbora manages.
                    "Sid": "CreateInTaggedParent",
                    "Effect": "Allow",
                    "Action": _EC2_CREATE,
                    "Resource": "*",
                    "Condition": {"StringEquals": MANAGED_TAG},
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


def _apps_policy(connection_id: uuid.UUID) -> dict[str, Any]:
    """Phase 4c: ECR, ECS, load balancers, and logs, limited to Nimbora's names (nimbora-*)."""
    execution_role = {"Fn::GetAtt": ["TaskExecutionRole", "Arn"]}
    return {
        "PolicyName": "nimbora-apps",
        "PolicyDocument": {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Sid": "Read",
                    "Effect": "Allow",
                    "Action": [
                        "elasticloadbalancing:Describe*",
                        "ecs:Describe*",
                        "ecs:List*",
                        "ecs:RegisterTaskDefinition",
                        "ecs:DeregisterTaskDefinition",
                        "ecr:GetAuthorizationToken",
                        "logs:DescribeLogGroups",
                    ],
                    "Resource": "*",
                },
                {
                    "Sid": "LoadBalancers",
                    "Effect": "Allow",
                    "Action": ["elasticloadbalancing:*"],
                    "Resource": [
                        _arn("elasticloadbalancing", "loadbalancer/app/nimbora-*"),
                        _arn("elasticloadbalancing", "targetgroup/nimbora-*"),
                        _arn("elasticloadbalancing", "listener/app/nimbora-*"),
                        _arn("elasticloadbalancing", "listener-rule/app/nimbora-*"),
                    ],
                },
                {
                    "Sid": "Ecs",
                    "Effect": "Allow",
                    "Action": ["ecs:*"],
                    "Resource": [
                        _arn("ecs", "cluster/nimbora-*"),
                        _arn("ecs", "service/nimbora-*"),
                        _arn("ecs", "task/nimbora-*"),
                        _arn("ecs", "task-definition/nimbora-*"),
                    ],
                },
                {
                    "Sid": "Images",
                    "Effect": "Allow",
                    "Action": ["ecr:*"],
                    "Resource": _arn("ecr", "repository/nimbora/*"),
                },
                {
                    "Sid": "Logs",
                    "Effect": "Allow",
                    "Action": ["logs:*"],
                    "Resource": [
                        _arn("logs", "log-group:/nimbora/*"),
                        _arn("logs", "log-group:/nimbora/*:*"),
                    ],
                },
                {
                    "Sid": "PassExecutionRole",
                    "Effect": "Allow",
                    "Action": ["iam:PassRole"],
                    "Resource": execution_role,
                    "Condition": {
                        "StringEquals": {"iam:PassedToService": "ecs-tasks.amazonaws.com"}
                    },
                },
                {
                    # ECS, load balancers, and RDS need their service-linked roles once per
                    # account; AWS creates them on first use if the caller may.
                    "Sid": "ServiceLinkedRoles",
                    "Effect": "Allow",
                    "Action": ["iam:CreateServiceLinkedRole"],
                    "Resource": "*",
                    "Condition": {
                        "StringEquals": {
                            "iam:AWSServiceName": [
                                "ecs.amazonaws.com",
                                "elasticloadbalancing.amazonaws.com",
                                "rds.amazonaws.com",
                            ]
                        }
                    },
                },
                {
                    # Lets verification confirm this template version is deployed.
                    "Sid": "SeeExecutionRole",
                    "Effect": "Allow",
                    "Action": ["iam:GetRole"],
                    "Resource": execution_role,
                },
            ],
        },
    }


def _databases_policy() -> dict[str, Any]:
    """Phase 4d: RDS PostgreSQL named nimbora-*, its AWS-managed password secret, and the
    connection's own KMS key for those secrets."""
    key = {"Fn::GetAtt": ["SecretsKey", "Arn"]}
    return {
        "PolicyName": "nimbora-databases",
        "PolicyDocument": {
            "Version": "2012-10-17",
            "Statement": [
                {"Sid": "Read", "Effect": "Allow", "Action": ["rds:Describe*"], "Resource": "*"},
                {
                    "Sid": "Databases",
                    "Effect": "Allow",
                    "Action": ["rds:*"],
                    "Resource": [
                        _arn("rds", "db:nimbora-*"),
                        _arn("rds", "subgrp:nimbora-*"),
                        _arn("rds", "snapshot:nimbora-*"),
                    ],
                },
                {
                    # Creating an instance also authorizes the default parameter and option groups.
                    "Sid": "DefaultGroups",
                    "Effect": "Allow",
                    "Action": ["rds:CreateDBInstance", "rds:ModifyDBInstance"],
                    "Resource": [_arn("rds", "pg:default.*"), _arn("rds", "og:default:*")],
                },
                {
                    "Sid": "ManagedPasswords",
                    "Effect": "Allow",
                    "Action": [
                        "secretsmanager:CreateSecret",
                        "secretsmanager:TagResource",
                        "secretsmanager:DescribeSecret",
                    ],
                    "Resource": _arn("secretsmanager", "secret:rds!db-*"),
                },
                {
                    "Sid": "SecretsKey",
                    "Effect": "Allow",
                    "Action": [
                        "kms:DescribeKey",
                        "kms:CreateGrant",
                        "kms:Encrypt",
                        "kms:GenerateDataKey",
                        "kms:Decrypt",
                    ],
                    "Resource": key,
                },
            ],
        },
    }


def _secrets_key(connection_id: uuid.UUID) -> dict[str, Any]:
    return {
        "Type": "AWS::KMS::Key",
        "DeletionPolicy": "Retain",  # snapshots and retained secrets may still need it
        "UpdateReplacePolicy": "Retain",
        "Properties": {
            "Description": "Encrypts passwords of databases Nimbora creates.",
            "EnableKeyRotation": True,
            "KeyPolicy": {
                "Version": "2012-10-17",
                "Statement": [
                    {
                        # Standard: IAM policies in this account decide who may use the key.
                        "Sid": "AccountIam",
                        "Effect": "Allow",
                        "Principal": {
                            "AWS": {"Fn::Sub": "arn:${AWS::Partition}:iam::${AWS::AccountId}:root"}
                        },
                        "Action": "kms:*",
                        "Resource": "*",
                    }
                ],
            },
            "Tags": [{"Key": "managed-by", "Value": "nimbora"}],
        },
    }


def _sites_policy(connection_id: uuid.UUID) -> dict[str, Any]:
    """Phase 4e: static sites in S3 buckets named nimbora-site-* behind CloudFront
    distributions tagged managed-by=nimbora; and reading this role's own template version."""
    buckets = {"Fn::Sub": "arn:${AWS::Partition}:s3:::nimbora-site-*"}
    objects = {"Fn::Sub": "arn:${AWS::Partition}:s3:::nimbora-site-*/*"}
    distributions = {
        "Fn::Sub": "arn:${AWS::Partition}:cloudfront::${AWS::AccountId}:distribution/*"
    }
    return {
        "PolicyName": "nimbora-sites",
        "PolicyDocument": {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Sid": "SiteBuckets",
                    "Effect": "Allow",
                    "Action": ["s3:*"],
                    "Resource": [buckets, objects],
                },
                {
                    "Sid": "Read",
                    "Effect": "Allow",
                    "Action": [
                        "cloudfront:Get*",
                        "cloudfront:List*",
                        "cloudfront:CreateOriginAccessControl",
                        "cloudfront:UpdateOriginAccessControl",
                        "cloudfront:DeleteOriginAccessControl",
                    ],
                    "Resource": "*",
                },
                {
                    "Sid": "CreateTaggedDistributions",
                    "Effect": "Allow",
                    "Action": [
                        "cloudfront:CreateDistribution",
                        "cloudfront:TagResource",
                    ],
                    "Resource": distributions,
                    "Condition": {"StringEquals": REQUEST_TAG},
                },
                {
                    "Sid": "ManageTaggedDistributions",
                    "Effect": "Allow",
                    "Action": [
                        "cloudfront:UpdateDistribution",
                        "cloudfront:DeleteDistribution",
                        "cloudfront:CreateInvalidation",
                        "cloudfront:TagResource",
                        "cloudfront:UntagResource",
                    ],
                    "Resource": distributions,
                    "Condition": {"StringEquals": MANAGED_TAG},
                },
                {
                    # Verification reads the nimbora-template tag on this role.
                    "Sid": "SeeOwnRole",
                    "Effect": "Allow",
                    "Action": ["iam:GetRole", "iam:ListRoleTags"],
                    "Resource": {
                        "Fn::Sub": "arn:${AWS::Partition}:iam::${AWS::AccountId}:role/"
                        + role_name(connection_id)
                    },
                },
            ],
        },
    }


def _app_secrets_policy() -> dict[str, Any]:
    """Phase 5a: one Secrets Manager secret per environment, named nimbora/*, holding the app's
    secret variables. Encrypted with SecretsKey (the access role already may use it)."""
    secrets = _arn("secretsmanager", "secret:nimbora/*")
    return {
        "PolicyName": "nimbora-app-secrets",
        "PolicyDocument": {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Sid": "CreateTaggedSecrets",
                    "Effect": "Allow",
                    "Action": ["secretsmanager:CreateSecret", "secretsmanager:TagResource"],
                    "Resource": secrets,
                    "Condition": {"StringEquals": REQUEST_TAG},
                },
                {
                    "Sid": "ManageTaggedSecrets",
                    "Effect": "Allow",
                    "Action": [
                        "secretsmanager:PutSecretValue",
                        "secretsmanager:DescribeSecret",
                        "secretsmanager:DeleteSecret",
                        "secretsmanager:RestoreSecret",
                    ],
                    "Resource": secrets,
                    "Condition": {"StringEquals": MANAGED_TAG},
                },
            ],
        },
    }


def _certificates_policy() -> dict[str, Any]:
    """Phase 5b: ACM certificates for custom domains (requested by Nimbora's worker) and the
    load balancer's placeholder certificate (imported by OpenTofu), all tagged managed-by=nimbora.
    Listener certificates and host rules fall under the apps policy's load balancer statement."""
    return {
        "PolicyName": "nimbora-certificates",
        "PolicyDocument": {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Sid": "Read",
                    "Effect": "Allow",
                    "Action": [
                        "acm:DescribeCertificate",
                        "acm:GetCertificate",
                        "acm:ListCertificates",
                        "acm:ListTagsForCertificate",
                    ],
                    "Resource": "*",
                },
                {
                    "Sid": "CreateTagged",
                    "Effect": "Allow",
                    "Action": [
                        "acm:RequestCertificate",
                        "acm:ImportCertificate",
                        "acm:AddTagsToCertificate",
                    ],
                    "Resource": "*",
                    "Condition": {"StringEquals": REQUEST_TAG},
                },
                {
                    "Sid": "ManageTagged",
                    "Effect": "Allow",
                    "Action": [
                        "acm:DeleteCertificate",
                        "acm:ImportCertificate",
                        "acm:AddTagsToCertificate",
                        "acm:RemoveTagsFromCertificate",
                    ],
                    "Resource": "*",
                    "Condition": {"StringEquals": MANAGED_TAG},
                },
            ],
        },
    }


def _observe_policy() -> dict[str, Any]:
    """Phase 5c: read metrics for the charts on environment pages. CloudWatch has no
    resource-level permissions for reading metrics; the role can only read, never write or
    create alarms. App logs fall under the apps policy (log groups /nimbora/*)."""
    return {
        "PolicyName": "nimbora-observe",
        "PolicyDocument": {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Sid": "ReadMetrics",
                    "Effect": "Allow",
                    "Action": ["cloudwatch:GetMetricData", "cloudwatch:ListMetrics"],
                    "Resource": "*",
                },
                {
                    # Phase 5f: daily costs by the nimbora-stack tag (about $0.01 per request).
                    "Sid": "ReadCosts",
                    "Effect": "Allow",
                    "Action": ["ce:GetCostAndUsage", "ce:ListCostAllocationTags"],
                    "Resource": "*",
                },
            ],
        },
    }


def _task_execution_role(connection_id: uuid.UUID) -> dict[str, Any]:
    """Used by ECS to pull Nimbora's images and write logs; apps get no AWS permissions."""
    return {
        "Type": "AWS::IAM::Role",
        "Properties": {
            "RoleName": execution_role_name(connection_id),
            "Description": "ECS task execution role for apps deployed by Nimbora.",
            "AssumeRolePolicyDocument": {
                "Version": "2012-10-17",
                "Statement": [
                    {
                        "Effect": "Allow",
                        "Principal": {"Service": "ecs-tasks.amazonaws.com"},
                        "Action": "sts:AssumeRole",
                        "Condition": {
                            "StringEquals": {"aws:SourceAccount": {"Ref": "AWS::AccountId"}}
                        },
                    }
                ],
            },
            "Policies": [
                {
                    "PolicyName": "nimbora-task-execution",
                    "PolicyDocument": {
                        "Version": "2012-10-17",
                        "Statement": [
                            {
                                "Effect": "Allow",
                                "Action": ["ecr:GetAuthorizationToken"],
                                "Resource": "*",
                            },
                            {
                                "Effect": "Allow",
                                "Action": [
                                    "ecr:BatchGetImage",
                                    "ecr:GetDownloadUrlForLayer",
                                    "ecr:BatchCheckLayerAvailability",
                                ],
                                "Resource": _arn("ecr", "repository/nimbora/*"),
                            },
                            {
                                "Effect": "Allow",
                                "Action": ["logs:CreateLogStream", "logs:PutLogEvents"],
                                "Resource": _arn("logs", "log-group:/nimbora/*:*"),
                            },
                            {
                                # Database passwords for ECS secrets. Other RDS secrets in the
                                # account use other keys, so this role cannot decrypt them.
                                "Effect": "Allow",
                                "Action": ["secretsmanager:GetSecretValue"],
                                "Resource": _arn("secretsmanager", "secret:rds!db-*"),
                            },
                            {
                                # Apps' secret variables (5a). Nimbora writes them; apps only
                                # receive them as environment variables at task start.
                                "Effect": "Allow",
                                "Action": ["secretsmanager:GetSecretValue"],
                                "Resource": _arn("secretsmanager", "secret:nimbora/*"),
                            },
                            {
                                "Effect": "Allow",
                                "Action": ["kms:Decrypt"],
                                "Resource": {"Fn::GetAtt": ["SecretsKey", "Arn"]},
                            },
                        ],
                    },
                }
            ],
            "Tags": [{"Key": "managed-by", "Value": "nimbora"}],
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
    """The role Nimbora assumes, the bucket that holds OpenTofu state (4b), and the ECS task
    execution role for deployed apps (4c)."""
    bucket_arn = {"Fn::GetAtt": ["StateBucket", "Arn"]}
    return {
        "AWSTemplateFormatVersion": "2010-09-09",
        "Description": (
            f"Lets Nimbora assume a role in this account (template {TEMPLATE_VERSION}): "
            "OpenTofu state, networks tagged managed-by=nimbora, apps on ECS, PostgreSQL, "
            "static sites, app secrets, certificates, read-only metrics and costs, named or "
            "tagged nimbora."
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
            "TaskExecutionRole": _task_execution_role(connection_id),
            "SecretsKey": _secrets_key(connection_id),
            "SecretsKeyAlias": {
                "Type": "AWS::KMS::Alias",
                "Properties": {
                    "AliasName": secrets_key_alias(connection_id),
                    "TargetKeyId": {"Ref": "SecretsKey"},
                },
            },
            "NimboraAccessRole": {
                "Type": "AWS::IAM::Role",
                "Properties": {
                    "RoleName": role_name(connection_id),
                    "Description": "Assumed by Nimbora with an external ID.",
                    "MaxSessionDuration": 3600,
                    "AssumeRolePolicyDocument": trust_policy(principal_arn, external_id),
                    "Policies": [
                        _state_policy(bucket_arn),
                        _network_policy(),
                        _apps_policy(connection_id),
                        _databases_policy(),
                        _sites_policy(connection_id),
                        _app_secrets_policy(),
                        _certificates_policy(),
                        _observe_policy(),
                    ],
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
            "TaskExecutionRoleArn": {"Value": {"Fn::GetAtt": ["TaskExecutionRole", "Arn"]}},
            "SecretsKeyArn": {"Value": {"Fn::GetAtt": ["SecretsKey", "Arn"]}},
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
