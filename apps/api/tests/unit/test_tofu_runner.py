"""The OpenTofu runner's safety properties (no network installs, minimal environment)."""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path

import pytest

from nimbora.core.config import Settings
from nimbora.modules.infra import tofu
from nimbora.modules.providers.aws.sts import SessionCredentials

TOFU = os.environ.get("NIMBORA_TEST_TOFU")
CREDS = SessionCredentials("ASIAEXAMPLE", "secret-access-key-value", "session-token-value")


def settings(tmp_path: Path, **kw: object) -> Settings:
    values: dict[str, object] = {
        "environment": "test",
        "tofu_path": TOFU or "tofu",
        "tofu_mirror_dir": tmp_path / "empty-mirror",
        "tofu_plugin_cache_dir": tmp_path / "cache",
        **kw,
    }
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


def workspace(tmp_path: Path, s: Settings) -> tofu.Workspace:
    return tofu.prepare(
        s, tmp_path / "ws", kind="network", region="eu-west-1",
        state_bucket="nimbora-state-123456789012-abcdefabcdef",
        state_key=f"nimbora/{uuid.uuid4()}/network.tfstate",
        variables={"stack_id": uuid.uuid4().hex, "cidr_block": "10.40.0.0/16"},
    )  # fmt: skip


def test_environment_carries_only_the_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NIMBORA_SECRET_KEY", "worker-secret")
    monkeypatch.setenv("NIMBORA_DATABASE_URL", "postgresql+asyncpg://x")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIA-NIMBORA-OWN")
    ws = workspace(tmp_path, settings(tmp_path))
    env = tofu.environment(ws, CREDS, "eu-west-1")
    assert not any(k.startswith("NIMBORA_") for k in env)
    assert env["AWS_ACCESS_KEY_ID"] == "ASIAEXAMPLE"  # the job's session, not Nimbora's own keys
    assert env["AWS_SESSION_TOKEN"] == "session-token-value"
    assert env["AWS_EC2_METADATA_DISABLED"] == "true"  # no fallback to the worker's instance role
    assert env["TF_CLI_CONFIG_FILE"] == str(ws.root / "tofu.rc")


def test_generated_files(tmp_path: Path) -> None:
    ws = workspace(tmp_path, settings(tmp_path))
    rc = (ws.root / "tofu.rc").read_text()
    assert "filesystem_mirror" in rc
    assert "direct" not in rc  # no registry downloads at run time
    backend = (ws.root / "backend.hcl").read_text()
    assert "use_lockfile = true" in backend
    assert "endpoints" not in backend  # real AWS unless an endpoint override is configured
    tfvars = json.loads((ws.module / "terraform.tfvars.json").read_text())
    assert set(tfvars) == {"region", "stack_id", "cidr_block"}
    assert (ws.module / ".terraform.lock.hcl").exists()
    assert not (ws.module / "nimbora_endpoints_override.tf.json").exists()


def test_capped_log_redacts_and_truncates(tmp_path: Path) -> None:
    log = tofu.CappedLog(tmp_path / "x.log", 64, [CREDS.secret_access_key])
    log.write(b"key=secret-access-key-value ok\n")
    log.write(b"x" * 100)
    log.close()
    text = (tmp_path / "x.log").read_text()
    assert "secret-access-key-value" not in text
    assert "[REDACTED]" in text
    assert "Output truncated" in text


def test_summarize_counts_replacements() -> None:
    show = {
        "resource_changes": [
            {"address": "a", "change": {"actions": ["create"]}},
            {"address": "b", "change": {"actions": ["delete", "create"]}},
            {"address": "c", "change": {"actions": ["update"]}},
            {"address": "d", "change": {"actions": ["no-op"]}},
            {"address": "e", "change": {"actions": ["delete"]}},
        ]
    }
    out = tofu.summarize(json.dumps(show).encode())
    assert (out["add"], out["change"], out["destroy"]) == (2, 1, 2)
    assert [r["address"] for r in out["resources"]] == ["a", "b", "c", "e"]


@pytest.mark.skipif(not TOFU, reason="needs NIMBORA_TEST_TOFU")
async def test_init_refuses_providers_outside_the_mirror(tmp_path: Path) -> None:
    """Even with network access, an empty mirror means init fails: nothing is downloaded."""
    s = settings(tmp_path)
    (tmp_path / "empty-mirror").mkdir()
    ws = workspace(tmp_path, s)
    log = tofu.CappedLog(tmp_path / "init.log", 1 << 20, [])
    env = tofu.environment(ws, CREDS, "eu-west-1")
    code, _ = await tofu.run(
        s, ["init", "-backend=false", "-input=false", "-no-color", "-lockfile=readonly"],
        ws=ws, env=env, log=log, heartbeat=lambda: None,
    )  # fmt: skip
    log.close()
    assert code != 0
    text = (tmp_path / "init.log").read_text()
    assert "registry.opentofu.org/hashicorp/aws" in text
    assert not list((tmp_path / "cache").rglob("terraform-provider-aws*"))


def test_drift_ignores_deployment_fields_and_mirrored_bucket_attributes() -> None:
    show = {
        "resource_drift": [
            {"address": "aws_cloudfront_distribution.site", "type": "aws_cloudfront_distribution",
             "change": {"actions": ["update"], "before": {"origin": 1, "comment": "a"}, "after": {"origin": 2, "comment": "a"}}},
            {"address": "aws_s3_bucket.site", "type": "aws_s3_bucket",
             "change": {"actions": ["update"], "before": {"policy": "x"}, "after": {"policy": "y"}}},
            {"address": "aws_s3_bucket_public_access_block.site", "type": "aws_s3_bucket_public_access_block",
             "change": {"actions": ["delete"], "before": {"block_public_acls": True}, "after": None}},
            {"address": "aws_vpc.main", "type": "aws_vpc",
             "change": {"actions": ["update"], "before": {"tags": {"a": "1"}}, "after": {"tags": {}}}},
            {"address": "aws_subnet.a", "type": "aws_subnet",
             "change": {"actions": ["update"], "before": {"tags": None}, "after": {"tags": {}}}},
            {"address": "aws_security_group.alb", "type": "aws_security_group",
             "change": {"actions": ["update"], "before": {"ingress": []}, "after": {"ingress": [1]}}},
        ]
    }  # fmt: skip
    out = tofu.summarize_drift(json.dumps(show).encode())
    assert [(d["address"], d["attributes"]) for d in out] == [
        ("aws_s3_bucket_public_access_block.site", ["*"]),
        ("aws_vpc.main", ["tags"]),
    ]
