"""Run OpenTofu on the worker for Nimbora's own modules.

- Only modules shipped in ``tofu_modules/`` run. Inputs reach them as a JSON variables file and
  a generated backend config; both are built from validated values.
- Providers install only from the local mirror (no network downloads) and must match the
  committed lock file (``-lockfile=readonly``).
- The process gets a minimal environment: the job's STS session, nothing else from the worker.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import shutil
import signal
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from nimbora.core.config import Settings
from nimbora.modules.providers.aws.sts import SessionCredentials

MODULES = Path(__file__).parent / "tofu_modules"
MODULE_DIRS = {
    "network": MODULES / "aws_network",
    "service": MODULES / "aws_service",
    "postgres": MODULES / "aws_postgres",
    "site": MODULES / "aws_site",
}
# Emulators only (aws_endpoint_url set); never applied against real AWS:
# - moto's CloudFront returns two fields real AWS leaves out (a change on every plan);
# - moto's S3 ignores policy conditions, so the TLS-only Deny would deny everything. The
#   statement stays in the module (checked by tests/unit/test_tofu_modules.py).
_EMULATOR_IGNORES = {
    "site": {
        "aws_s3_bucket_policy": {
            "site": {
                "policy": (
                    '{"Version": "2012-10-17", "Statement": [{"Sid": "CloudFrontOnly", '
                    '"Effect": "Allow", "Principal": {"Service": "cloudfront.amazonaws.com"}, '
                    '"Action": "s3:GetObject", "Resource": "${aws_s3_bucket.site.arn}/*", '
                    '"Condition": {"StringEquals": {"AWS:SourceArn": '
                    '"${aws_cloudfront_distribution.site.arn}"}}}]}'
                )
            }
        },
        "aws_cloudfront_distribution": {
            "site": {
                "lifecycle": {
                    "ignore_changes": [
                        "origin",
                        "default_cache_behavior[0].forwarded_values",
                        "viewer_certificate[0].ssl_support_method",
                    ]
                }
            }
        },
    }
}
# Services the modules call; an endpoint override (emulators) applies to all of them.
_ENDPOINT_SERVICES = (
    "ec2", "s3", "sts", "iam", "ecs", "ecr", "elbv2", "cloudwatchlogs", "rds", "secretsmanager",
    "kms", "cloudfront", "acm",
)  # fmt: skip
TRUNCATED = b"\n[nimbora] Output truncated.\n"
_HEARTBEAT_SECONDS = 15


class TofuError(Exception):
    """A failed OpenTofu step. Messages are safe to show."""


@dataclass(frozen=True, slots=True)
class Workspace:
    root: Path
    module: Path
    ca_bundle: Path | None = None


class CappedLog:
    """Appends output to a file, redacting secrets and stopping at a size cap."""

    def __init__(self, path: Path, cap: int, secrets: list[str]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path, self.cap = path, cap
        self.secrets = [s.encode() for s in secrets if s]
        self.written = path.stat().st_size if path.exists() else 0
        self.truncated = self.written >= cap
        self._file = path.open("ab")

    def write(self, chunk: bytes) -> None:
        for secret in self.secrets:
            chunk = chunk.replace(secret, b"[REDACTED]")
        if self.truncated:
            return
        room = self.cap - self.written
        if len(chunk) > room:
            chunk, self.truncated = chunk[: max(room, 0)] + TRUNCATED, True
        self._file.write(chunk)
        self._file.flush()
        self.written += len(chunk)

    def note(self, text: str) -> None:
        self.write(f"\n[nimbora] {text}\n".encode())

    def close(self) -> int:
        self._file.close()
        return self.written


def _hcl_string(value: str) -> str:
    # Values are validated upstream (bucket names, IDs, regions, URLs); JSON escaping is also
    # valid HCL for these characters.
    return json.dumps(value)


def prepare(
    settings: Settings,
    root: Path,
    *,
    kind: str,
    region: str,
    state_bucket: str,
    state_key: str,
    variables: dict[str, Any],
) -> Workspace:
    module = root / "module"
    shutil.copytree(MODULE_DIRS[kind], module)
    (module / "terraform.tfvars.json").write_text(json.dumps({"region": region, **variables}))
    backend = [
        f"bucket = {_hcl_string(state_bucket)}",
        f"key = {_hcl_string(state_key)}",
        f"region = {_hcl_string(region)}",
        "use_lockfile = true",
        "encrypt = true",
    ]
    endpoint = settings.aws_endpoint_url
    if endpoint:
        url = _hcl_string(endpoint)
        backend += [
            f"endpoints = {{ s3 = {url}, sts = {url} }}",
            "use_path_style = true",
            "skip_credentials_validation = true",
            "skip_requesting_account_id = true",
            "skip_metadata_api_check = true",
        ]
        override = {
            "provider": {
                "aws": {
                    "skip_credentials_validation": True,
                    "skip_requesting_account_id": True,
                    "skip_metadata_api_check": True,
                    "s3_use_path_style": True,
                    "endpoints": dict.fromkeys(_ENDPOINT_SERVICES, endpoint),
                }
            }
        }
        (module / "nimbora_endpoints_override.tf.json").write_text(json.dumps(override))
        if kind in _EMULATOR_IGNORES:
            (module / "nimbora_emulator_override.tf.json").write_text(
                json.dumps({"resource": _EMULATOR_IGNORES[kind]})
            )
    (root / "backend.hcl").write_text("\n".join(backend) + "\n")
    settings.tofu_plugin_cache_dir.mkdir(parents=True, exist_ok=True)
    (root / "tofu.rc").write_text(
        "provider_installation {\n"
        "  filesystem_mirror {\n"
        f"    path    = {_hcl_string(str(settings.tofu_mirror_dir.resolve()))}\n"
        # Only the providers Nimbora's modules pin (tls: the load balancer's placeholder cert).
        '    include = ["registry.opentofu.org/hashicorp/aws",'
        ' "registry.opentofu.org/hashicorp/tls"]\n'
        "  }\n"
        "}\n"
        f"plugin_cache_dir = {_hcl_string(str(settings.tofu_plugin_cache_dir.resolve()))}\n"
    )
    return Workspace(root=root, module=module, ca_bundle=settings.aws_ca_bundle)


def environment(ws: Workspace, creds: SessionCredentials, region: str) -> dict[str, str]:
    return {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "HOME": str(ws.root),
        "TF_CLI_CONFIG_FILE": str(ws.root / "tofu.rc"),
        "TF_IN_AUTOMATION": "1",
        "TF_INPUT": "0",
        "CHECKPOINT_DISABLE": "1",
        "AWS_ACCESS_KEY_ID": creds.access_key_id,
        "AWS_SECRET_ACCESS_KEY": creds.secret_access_key,
        "AWS_SESSION_TOKEN": creds.session_token,
        "AWS_REGION": region,
        "AWS_CONFIG_FILE": os.devnull,
        "AWS_SHARED_CREDENTIALS_FILE": os.devnull,
        "AWS_EC2_METADATA_DISABLED": "true",
        **({"AWS_CA_BUNDLE": str(ca_bundle)} if (ca_bundle := ws.ca_bundle) else {}),
    }


async def _kill(proc: asyncio.subprocess.Process) -> None:
    with contextlib.suppress(ProcessLookupError):
        os.killpg(proc.pid, signal.SIGINT)  # lets OpenTofu release the state lock
    try:
        await asyncio.wait_for(proc.wait(), timeout=30)
    except TimeoutError:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
        await proc.wait()


async def run(
    settings: Settings,
    args: list[str],
    *,
    ws: Workspace,
    env: dict[str, str],
    log: CappedLog,
    heartbeat: Callable[[], None],
    capture: bool = False,
) -> tuple[int, bytes]:
    """Run ``tofu <args>`` in the module directory. Output goes to the log unless captured."""
    log.note("$ tofu " + " ".join(args))
    try:
        proc = await asyncio.create_subprocess_exec(
            settings.tofu_path,
            *args,
            cwd=ws.module,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE if capture else asyncio.subprocess.STDOUT,
            env=env,
            start_new_session=True,
        )
    except FileNotFoundError as exc:
        raise TofuError("OpenTofu is not installed on the worker.") from exc
    captured = bytearray()
    stdout = proc.stdout
    if stdout is None:  # pragma: no cover - PIPE always provides it
        raise TofuError("Could not read OpenTofu output.")

    async def pump() -> None:
        while chunk := await stdout.read(64 * 1024):
            if capture:
                captured.extend(chunk)
            else:
                log.write(chunk)
        if capture and proc.stderr is not None:
            log.write(await proc.stderr.read())
        await proc.wait()

    async def beat() -> None:
        while True:
            heartbeat()
            await asyncio.sleep(_HEARTBEAT_SECONDS)

    beater = asyncio.create_task(beat())
    try:
        await asyncio.wait_for(pump(), timeout=settings.infra_timeout_seconds)
    except TimeoutError:
        await _kill(proc)
        log.note("OpenTofu timed out.")
        raise TofuError(
            f"OpenTofu did not finish within {settings.infra_timeout_seconds // 60} minutes."
        ) from None
    except asyncio.CancelledError:
        await _kill(proc)
        log.note("Canceled.")
        raise
    finally:
        beater.cancel()
    return proc.returncode or 0, bytes(captured)


def init_args() -> list[str]:
    return [
        "init",
        "-input=false",
        "-no-color",
        "-lockfile=readonly",
        "-backend-config=../backend.hcl",
    ]


# Not drift, on real AWS too:
# - attributes Nimbora changes on purpose through the AWS API (deployments);
# - aws_s3_bucket attributes that mirror separate resources (policy, encryption, ...). The
#   bucket's state is written before those resources exist, so refresh always "finds" them.
MANAGED_OUTSIDE_TOFU: dict[str, frozenset[str]] = {
    "aws_cloudfront_distribution": frozenset({"origin", "status", "last_modified_time", "etag"}),
    "aws_ecs_service": frozenset({"task_definition", "desired_count", "load_balancer"}),
    # Rules are separate aws_vpc_security_group_*_rule resources, checked on their own.
    "aws_security_group": frozenset({"ingress", "egress"}),
    "aws_s3_bucket": frozenset(
        {
            "policy",
            "server_side_encryption_configuration",
            "versioning",
            "lifecycle_rule",
            "acl",
            "grant",
            "logging",
            "website",
            "cors_rule",
            "replication_configuration",
            "object_lock_configuration",
        }
    ),
}
# Emulators only: fields moto reports differently from AWS.
EMULATOR_DRIFT_IGNORES: dict[str, frozenset[str]] = {
    "aws_cloudfront_distribution": frozenset({"aliases"}),
}


def _empty(value: Any) -> bool:
    return value is None or value == {} or value == [] or value == ""


def changed_attributes(before: Any, after: Any) -> list[str]:
    """Top-level attribute names whose values differ (null and empty count as equal)."""
    if not isinstance(before, dict) or not isinstance(after, dict):
        return [] if before == after else ["*"]
    return sorted(
        k
        for k in set(before) | set(after)
        if before.get(k) != after.get(k) and not (_empty(before.get(k)) and _empty(after.get(k)))
    )


def summarize_drift(
    show_json: bytes, *, ignore: dict[str, frozenset[str]] | None = None
) -> list[dict[str, Any]]:
    """Resources changed outside OpenTofu, from ``tofu show -json`` of a refresh-only plan,
    with the attributes that changed. Attributes in ``ignore`` (per resource type) don't count."""
    ignore = ignore or {}
    data = json.loads(show_json)
    out = []
    for rc in data.get("resource_drift") or []:
        change = rc.get("change") or {}
        actions = list(change.get("actions") or [])
        if actions in (["no-op"], ["read"]):
            continue
        skip = MANAGED_OUTSIDE_TOFU.get(str(rc.get("type")), frozenset()) | ignore.get(
            str(rc.get("type")), frozenset()
        )
        attrs = [
            a
            for a in changed_attributes(change.get("before"), change.get("after"))
            if a not in skip
        ]
        if actions == ["update"] and not attrs:
            continue
        out.append({"address": str(rc.get("address", "")), "actions": actions, "attributes": attrs})
    return out


def summarize(show_json: bytes) -> dict[str, Any]:
    """Counts and per-resource actions from ``tofu show -json <plan>``."""
    data = json.loads(show_json)
    add = change = destroy = 0
    resources: list[dict[str, Any]] = []
    for rc in data.get("resource_changes") or []:
        actions = list((rc.get("change") or {}).get("actions") or [])
        if actions in (["no-op"], ["read"]):
            continue
        add += "create" in actions
        change += actions == ["update"]
        destroy += "delete" in actions
        resources.append({"address": str(rc.get("address", "")), "actions": actions})
    return {"add": add, "change": change, "destroy": destroy, "resources": resources}
