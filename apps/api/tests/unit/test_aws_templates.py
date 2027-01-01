from __future__ import annotations

import json
import uuid

import pytest
from cfnlint.api import ManualArgs, lint

from nimbora.modules.providers.aws import templates

PRINCIPAL = "arn:aws:iam::111111111111:role/nimbora-worker"
EXTERNAL_ID = "nimbora-" + "a" * 32


def test_cloudformation_template_passes_cfn_lint() -> None:
    cid = uuid.uuid4()
    body = json.dumps(templates.cloudformation_template(PRINCIPAL, EXTERNAL_ID, cid))
    matches = lint(body, config=ManualArgs(regions=["us-east-1", "eu-west-1"]))
    assert [str(m) for m in matches] == []


def test_role_trusts_only_nimbora_with_the_external_id() -> None:
    policy = templates.trust_policy(PRINCIPAL, EXTERNAL_ID)
    [stmt] = policy["Statement"]
    assert stmt["Effect"] == "Allow"
    assert stmt["Action"] == "sts:AssumeRole"
    assert stmt["Principal"] == {"AWS": PRINCIPAL}
    assert stmt["Condition"] == {"StringEquals": {"sts:ExternalId": EXTERNAL_ID}}


def test_names_fit_aws_limits() -> None:
    cid = uuid.uuid4()
    assert len(templates.role_name(cid)) <= 64
    assert len(templates.stack_name(cid)) <= 128


@pytest.mark.parametrize(
    ("arn", "account"),
    [
        ("arn:aws:iam::123456789012:role/NimboraAccess-abc", "123456789012"),
        ("arn:aws:iam::123456789012:role/team/ops/Nimbora+=,.@_-", "123456789012"),
    ],
)
def test_role_arns(arn: str, account: str) -> None:
    assert templates.account_of(arn) == account


@pytest.mark.parametrize(
    "arn",
    [
        "arn:aws:iam::123456789012:role/" + "x" * 65,
        "arn:aws:iam::123456789012:role/",
        "arn:aws:iam::123456789012:role/a\nb",
        " arn:aws:iam::123456789012:role/a",
    ],
)
def test_bad_role_arns(arn: str) -> None:
    with pytest.raises(ValueError, match="IAM role ARN"):
        templates.account_of(arn)


def test_task_execution_role_pulls_images_writes_logs_and_reads_db_passwords() -> None:
    cid = uuid.uuid4()
    t = templates.cloudformation_template(PRINCIPAL, EXTERNAL_ID, cid)
    role = t["Resources"]["TaskExecutionRole"]["Properties"]
    assert role["RoleName"] == templates.execution_role_name(cid)
    [trust] = role["AssumeRolePolicyDocument"]["Statement"]
    assert trust["Principal"] == {"Service": "ecs-tasks.amazonaws.com"}
    [policy] = role["Policies"]
    actions = {a for s in policy["PolicyDocument"]["Statement"] for a in s["Action"]}
    assert actions == {
        "ecr:GetAuthorizationToken", "ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer",
        "ecr:BatchCheckLayerAvailability", "logs:CreateLogStream", "logs:PutLogEvents",
        "secretsmanager:GetSecretValue", "kms:Decrypt",  # database passwords (4d), app secrets (5a)
    }  # fmt: skip


def test_access_role_passes_only_the_execution_role_to_ecs() -> None:
    t = templates.cloudformation_template(PRINCIPAL, EXTERNAL_ID, uuid.uuid4())
    apps = next(
        p for p in t["Resources"]["NimboraAccessRole"]["Properties"]["Policies"]
        if p["PolicyName"] == "nimbora-apps"
    )  # fmt: skip
    statements = {s["Sid"]: s for s in apps["PolicyDocument"]["Statement"]}
    passrole = statements["PassExecutionRole"]
    assert passrole["Resource"] == {"Fn::GetAtt": ["TaskExecutionRole", "Arn"]}
    assert passrole["Condition"] == {
        "StringEquals": {"iam:PassedToService": "ecs-tasks.amazonaws.com"}
    }
    # Wildcard actions only on resources named nimbora-* (or nimbora/* repositories, /nimbora/* logs).
    for sid in ("LoadBalancers", "Ecs", "Images", "Logs"):
        resources = statements[sid]["Resource"]
        for r in resources if isinstance(resources, list) else [resources]:
            assert "nimbora" in r["Fn::Sub"]


def test_template_versions_gate_features() -> None:
    assert not templates.supports_infra("4a-1")
    assert templates.supports_infra("4b-1")
    assert not templates.supports_ecs("4b-1")
    assert templates.supports_ecs("4c-1")
    assert not templates.supports_ecs(None)


def test_database_passwords_are_readable_only_with_the_connection_key() -> None:
    t = templates.cloudformation_template(PRINCIPAL, EXTERNAL_ID, uuid.uuid4())
    assert t["Resources"]["SecretsKey"]["Properties"]["EnableKeyRotation"] is True
    execution = t["Resources"]["TaskExecutionRole"]["Properties"]["Policies"][0]["PolicyDocument"]
    by_action = {a: s for s in execution["Statement"] for a in s["Action"]}
    assert by_action["kms:Decrypt"]["Resource"] == {"Fn::GetAtt": ["SecretsKey", "Arn"]}
    readable = {
        st["Resource"]["Fn::Sub"].rsplit(":", 1)[1]
        for st in execution["Statement"]
        if "secretsmanager:GetSecretValue" in st["Action"]
    }
    assert readable == {"rds!db-*", "nimbora/*"}  # database passwords (4d), app secrets (5a)
    access = t["Resources"]["NimboraAccessRole"]["Properties"]["Policies"]
    db = next(p for p in access if p["PolicyName"] == "nimbora-databases")["PolicyDocument"]
    for stmt in db["Statement"]:
        assert "secretsmanager:GetSecretValue" not in stmt["Action"]  # Nimbora never reads them
    assert templates.supports_databases("4d-1")
    assert not templates.supports_databases("4c-1")


def test_app_secrets_are_written_by_nimbora_and_never_read_by_it() -> None:
    t = templates.cloudformation_template(PRINCIPAL, EXTERNAL_ID, uuid.uuid4())
    access = t["Resources"]["NimboraAccessRole"]["Properties"]
    assert {"Key": "nimbora-template", "Value": templates.TEMPLATE_VERSION} in access["Tags"]
    policy = next(p for p in access["Policies"] if p["PolicyName"] == "nimbora-app-secrets")
    statements = {s["Sid"]: s for s in policy["PolicyDocument"]["Statement"]}
    assert statements["CreateTaggedSecrets"]["Condition"] == {"StringEquals": templates.REQUEST_TAG}
    assert statements["ManageTaggedSecrets"]["Condition"] == {"StringEquals": templates.MANAGED_TAG}
    for stmt in statements.values():
        assert stmt["Resource"]["Fn::Sub"].endswith(":secret:nimbora/*")
        assert "secretsmanager:GetSecretValue" not in stmt["Action"]  # write-only for Nimbora
    assert templates.app_secret_name(uuid.UUID(int=1)).startswith("nimbora/")
    assert templates.supports_app_secrets("5a-1")
    assert not templates.supports_app_secrets("4e-1")


def test_certificates_are_managed_only_when_tagged_by_nimbora() -> None:
    t = templates.cloudformation_template(PRINCIPAL, EXTERNAL_ID, uuid.uuid4())
    access = t["Resources"]["NimboraAccessRole"]["Properties"]
    assert {"Key": "nimbora-template", "Value": templates.TEMPLATE_VERSION} in access["Tags"]
    policy = next(p for p in access["Policies"] if p["PolicyName"] == "nimbora-certificates")
    statements = {s["Sid"]: s for s in policy["PolicyDocument"]["Statement"]}
    assert statements["CreateTagged"]["Condition"] == {"StringEquals": templates.REQUEST_TAG}
    assert statements["ManageTagged"]["Condition"] == {"StringEquals": templates.MANAGED_TAG}
    assert "acm:DeleteCertificate" in statements["ManageTagged"]["Action"]
    assert "acm:DeleteCertificate" not in statements["Read"]["Action"]
    # Exporting certificates (with private keys) is never allowed.
    actions = {a for s in policy["PolicyDocument"]["Statement"] for a in s["Action"]}
    assert "acm:ExportCertificate" not in actions
    assert templates.supports_domains("5b-1")
    assert not templates.supports_domains("5a-1")


def test_access_role_policies_fit_the_iam_inline_limit() -> None:
    """IAM allows 10,240 characters of inline policy per role (whitespace excluded). Resolved
    ARNs are longer than the Fn::Sub templates, so estimate them generously."""
    t = templates.cloudformation_template(PRINCIPAL, EXTERNAL_ID, uuid.uuid4())
    policies = t["Resources"]["NimboraAccessRole"]["Properties"]["Policies"]
    body = json.dumps([p["PolicyDocument"] for p in policies], separators=(",", ":"))
    body = body.replace("${AWS::Partition}", "aws-us-gov").replace("${AWS::AccountId}", "1" * 12)
    assert len(body) < 9_500, len(body)


def test_metrics_are_read_only() -> None:
    t = templates.cloudformation_template(PRINCIPAL, EXTERNAL_ID, uuid.uuid4())
    access = t["Resources"]["NimboraAccessRole"]["Properties"]
    assert {"Key": "nimbora-template", "Value": templates.TEMPLATE_VERSION} in access["Tags"]
    policy = next(p for p in access["Policies"] if p["PolicyName"] == "nimbora-observe")
    actions = {a for s in policy["PolicyDocument"]["Statement"] for a in s["Action"]}
    assert actions == {
        "cloudwatch:GetMetricData", "cloudwatch:ListMetrics", "ce:GetCostAndUsage",
        "ce:ListCostAllocationTags",
    }  # fmt: skip
    assert templates.supports_metrics("5c-1")
    assert not templates.supports_metrics("5b-1")


def test_costs_are_read_only() -> None:
    t = templates.cloudformation_template(PRINCIPAL, EXTERNAL_ID, uuid.uuid4())
    access = t["Resources"]["NimboraAccessRole"]["Properties"]
    policy = next(p for p in access["Policies"] if p["PolicyName"] == "nimbora-observe")
    stmt = next(s for s in policy["PolicyDocument"]["Statement"] if s["Sid"] == "ReadCosts")
    assert stmt["Action"] == ["ce:GetCostAndUsage", "ce:ListCostAllocationTags"]
    assert templates.supports_costs("5f-1")
    assert not templates.supports_costs("5c-1")
