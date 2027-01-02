"""Phase 7a: the `nimbora` CLI (apps/cli) against the real API, worker, deploy agent, and Caddy
(the fixture of test_deployments). It uses only an API token, as in CI."""

from __future__ import annotations

import io as stdio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from nimbora_cli.main import Io, run

from tests.integration.test_deployments import HOST, D, build, d, status
from tests.integration.test_tokens import make_token

__all__ = ["d"]
pytestmark = pytest.mark.integration
SCOPES = [
    "org:read", "project:read", "project:write", "environment:read", "deployment:write",
    "variables:write", "logs:read",
]  # fmt: skip


class Stdin(stdio.StringIO):
    def isatty(self) -> bool:
        return False


class Cli:
    def __init__(self, d: D, tmp: Path) -> None:
        self.transport: httpx.AsyncBaseTransport = d.api.client._transport  # the ASGI app
        self.env = {"NIMBORA_CONFIG": str(tmp / "nimbora.json")}

    async def __call__(self, *argv: str, stdin: str = "") -> tuple[int, str, str]:
        io = Io(
            stdout=stdio.StringIO(), stderr=stdio.StringIO(), stdin=Stdin(stdin), env=self.env,
            transport=self.transport, poll_seconds=0.1, prompt_secret=lambda _p: "",
        )  # fmt: skip
        code = await run(list(argv), io)
        return code, io.stdout.getvalue(), io.stderr.getvalue()  # type: ignore[attr-defined]


async def test_deploy_and_roll_back_from_the_cli(d: D, tmp_path: Path) -> None:
    cli = Cli(d, tmp_path)
    token = await make_token(d.api, d.owner, "acme", SCOPES)
    code, out, err = await cli(
        "login", "--url", "http://test", "--allow-http", "--token-stdin", stdin=token
    )
    assert code == 0, err
    assert "Organization: acme" in out
    assert token not in out + err

    assert (await cli("orgs"))[1].split("\n")[1].split()[:2] == ["acme", "acme"]
    code, out, _ = await cli("whoami")
    assert "role owner" in out
    assert "deployment:write" in out
    assert "deployment:approve" not in out  # tokens never approve
    assert "web" in (await cli("projects"))[1]
    code, out, _ = await cli("envs", "web", "--json")
    assert {(e["name"], e["protected"]) for e in json.loads(out)} == {
        ("production", False), ("live", True),
    }  # fmt: skip

    # Variables: plain from --value, secrets from stdin, never printed back.
    assert (await cli("vars", "set", "web", "production", "GREETING", "--value", "hi"))[0] == 0
    code, out, err = await cli(
        "vars", "set", "web", "production", "API_KEY", "--secret", stdin="cli-secret-42\n"
    )
    assert code == 0, err
    code, out, _ = await cli("vars", "list", "web", "production", "--json")
    variables = {v["name"]: v for v in json.loads(out)["variables"]}
    assert variables["GREETING"]["value"] == "hi"
    assert (variables["API_KEY"]["secret"], variables["API_KEY"]["value"]) == (True, None)
    assert "cli-secret-42" not in out

    # Builds: start one and follow its log to the end.
    first = await build(d, "one")
    code, out, err = await cli("builds", "start", "web", "--follow")
    assert code == 0, err
    second_id = out.strip().splitlines()[-1]
    assert "succeeded" in err
    code, out, _ = await cli("builds", "list", "web", "--json")
    assert [b["id"] for b in json.loads(out)][:2] == [second_id, first["id"]]
    code, log, _ = await cli("builds", "log", "web", second_id)
    assert code == 0
    assert log

    # Deploy v1, then v2, then roll back to v1, waiting each time.
    for build_id in (first["id"], second_id):
        code, out, err = await cli("deploy", "web", "production", "--build", build_id, "--wait")
        assert code == 0, err
        assert "succeeded" in err
    assert (await status(d, "production"))["live_release"]["version"] == 2
    code, out, err = await cli("rollback", "web", "production", "--release", "v1", "--wait")
    assert code == 0, err
    assert (await status(d, "production"))["live_release"]["version"] == 1
    assert (await d.via_proxy(HOST)).status_code == 200
    code, out, _ = await cli("status", "web", "production")
    assert "Live:    v1" in out
    code, out, _ = await cli("deployments", "web", "production", "--json")
    assert [(x["kind"], x["status"]) for x in json.loads(out)] == [
        ("rollback", "succeeded"), ("deploy", "succeeded"), ("deploy", "succeeded"),
    ]  # fmt: skip
    code, out, _ = await cli("releases", "web", "production")
    assert out.splitlines()[1].startswith("v2")

    # Logs of the running app.
    code, out, err = await cli("logs", "web", "production", "--since", "15m", "--json")
    assert code == 0, err
    assert json.loads(out)["source"] == "docker"

    # A protected environment stops at the approval a person must give.
    code, out, err = await cli("deploy", "web", "live", "--build", second_id, "--wait")
    assert code == 0, err
    assert "approve it in Nimbora" in err

    # Errors come back as the API's message with exit code 1.
    code, _, err = await cli("rollback", "web", "production", "--release", "v9")
    assert (code, "No release v9" in err) == (1, True)
    code, _, err = await cli("deploy", "web", "nope", "--build", second_id)
    assert (code, "Environment not found." in err) == (1, True)


async def test_the_token_limits_the_cli(d: D, tmp_path: Path) -> None:
    cli = Cli(d, tmp_path)
    token = await make_token(d.api, d.owner, "acme", ["org:read", "environment:read"])
    assert (
        await cli("login", "--url", "http://test", "--allow-http", "--token-stdin", stdin=token)
    )[0] == 0
    code, _, err = await cli("vars", "set", "web", "production", "X", "--value", "1")
    assert code == 1
    assert "variables:write" in err
    code, _, err = await cli(
        "deploy", "web", "production", "--build", "0" * 8 + "-0000-0000-0000-" + "0" * 12
    )
    assert code == 1
    assert "deployment:write" in err
    revoked: Any = await d.api.get("/orgs/acme/tokens", d.owner)
    [tok] = [t for t in revoked.json()["items"] if t["scopes"] == ["environment:read", "org:read"]]
    await d.api.delete(f"/orgs/acme/tokens/{tok['id']}", d.owner)
    code, _, err = await cli("whoami")
    assert code == 1
    assert "nimbora login" in err
