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
