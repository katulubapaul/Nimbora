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


def test_task_execution_role_only_pulls_nimbora_images_and_writes_logs() -> None:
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
