"""The CLI against a fake API (httpx.MockTransport): config handling, requests, output, and
exit codes. tests/integration/test_cli.py in apps/api drives it against the real API."""

from __future__ import annotations

import io as stdio
import json
import os
import stat
from pathlib import Path
from typing import Any

import httpx
import pytest

from nimbora_cli import config
from nimbora_cli.main import Io, run

TOKEN = "nbt_test_token_abcdef"


class FakeStdin(stdio.StringIO):
    def __init__(self, text: str = "", tty: bool = False) -> None:
        super().__init__(text)
        self._tty = tty

    def isatty(self) -> bool:
        return self._tty


def make_io(tmp_path: Path, handler: Any, stdin: str = "", **env: str) -> Io:
    return Io(
        stdout=stdio.StringIO(), stderr=stdio.StringIO(), stdin=FakeStdin(stdin),
        env={"NIMBORA_CONFIG": str(tmp_path / "config.json"), **env},
        transport=httpx.MockTransport(handler), poll_seconds=0,
        prompt_secret=lambda _p: TOKEN,
    )  # fmt: skip


def out(io: Io) -> str:
    return io.stdout.getvalue()  # type: ignore[attr-defined,no-any-return]


def err(io: Io) -> str:
    return io.stderr.getvalue()  # type: ignore[attr-defined,no-any-return]


def api(routes: dict[tuple[str, str], Any], seen: list[httpx.Request]) -> Any:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        key = (request.method, request.url.path)
        if key not in routes:
            return httpx.Response(404, json={"title": "Not found", "detail": "No route."})
        value = routes[key]
        value = value(request) if callable(value) else value
        if isinstance(value, httpx.Response):
            return value
        return httpx.Response(200, json=value)

    return handler


ORGS = [{"slug": "acme", "name": "Acme", "role": "owner", "permissions": ["org:read"]}]


async def test_login_stores_the_token_privately_and_never_prints_it(tmp_path: Path) -> None:
    seen: list[httpx.Request] = []
    handler = api({("GET", "/api/v1/orgs"): ORGS}, seen)
    io = make_io(tmp_path, handler)
    assert await run(["login", "--url", "https://nimbora.example.com/"], io) == 0
    assert "Organization: acme" in out(io)
    assert TOKEN not in out(io) + err(io)
    assert seen[0].headers["authorization"] == f"Bearer {TOKEN}"
    assert str(seen[0].url) == "https://nimbora.example.com/api/v1/orgs"
    file = tmp_path / "config.json"
    assert stat.S_IMODE(file.stat().st_mode) == 0o600
    assert json.loads(file.read_text()) == {
        "url": "https://nimbora.example.com", "token": TOKEN, "org": "acme",
    }  # fmt: skip

    io = make_io(tmp_path, handler)
    assert await run(["whoami"], io) == 0
    assert "acme on https://nimbora.example.com: role owner" in out(io)
    assert "permissions: org:read" in out(io)

    os.chmod(file, 0o644)  # readable by others: refuse
    io = make_io(tmp_path, handler)
    assert await run(["whoami"], io) == 1
    assert "chmod 600" in err(io)
    os.chmod(file, 0o600)

    io = make_io(tmp_path, handler)
    assert await run(["logout"], io) == 0
    assert "token" not in json.loads(file.read_text())
    io = make_io(tmp_path, handler)
    assert await run(["whoami"], io) == 1
    assert "Not signed in" in err(io)


async def test_token_from_stdin_and_environment(tmp_path: Path) -> None:
    seen: list[httpx.Request] = []
    handler = api({("GET", "/api/v1/orgs"): []}, seen)
    io = make_io(tmp_path, handler, stdin="nbt_from_stdin\n")
    assert await run(["login", "--url", "http://localhost:8000", "--token-stdin"], io) == 0
    assert seen[0].headers["authorization"] == "Bearer nbt_from_stdin"
    # CI: no file, only the environment.
    io = make_io(
        tmp_path / "none", handler, NIMBORA_URL="https://n.example.com", NIMBORA_TOKEN="nbt_env"
    )
    assert await run(["whoami"], io) == 0
    assert seen[-1].headers["authorization"] == "Bearer nbt_env"


@pytest.mark.parametrize(
    ("url", "message"),
    [
        ("http://nimbora.example.com", "plain http"),
        ("ftp://x", "Use the Nimbora URL"),
        ("https://user:pw@x.example.com", "cannot contain"),
        ("nimbora.example.com", "Use the Nimbora URL"),
    ],
)
async def test_login_refuses_unsafe_urls(tmp_path: Path, url: str, message: str) -> None:
    seen: list[httpx.Request] = []
    io = make_io(tmp_path, api({}, seen))
    assert await run(["login", "--url", url], io) == 1
    assert message in err(io)
    assert seen == []  # the token was not sent anywhere


def signed_in(tmp_path: Path) -> None:
    config.save(
        {"NIMBORA_CONFIG": str(tmp_path / "config.json")},
        config.Config(url="https://n.example.com", token=TOKEN, org="acme"),
    )


ENV = "/api/v1/orgs/acme/projects/web/environments/production"


async def test_deploy_waits_and_reports_failure(tmp_path: Path) -> None:
    signed_in(tmp_path)
    states = iter(["running", "failed"])
    seen: list[httpx.Request] = []

    def poll(_r: httpx.Request) -> dict[str, Any]:
        return {"id": "d1", "status": next(states), "error": "The app exited."}

    handler = api({
        ("POST", f"{ENV}/deployments"): httpx.Response(202, json={"id": "d1", "status": "queued"}),
        ("GET", f"{ENV}/deployments/d1"): poll,
    }, seen)  # fmt: skip
    io = make_io(tmp_path, handler)
    assert await run(["deploy", "web", "production", "--build", "b1", "--wait"], io) == 3
    assert json.loads(seen[0].content) == {"build_id": "b1"}
    assert "Deployment d1: running" in err(io)
    assert "The deployment failed: The app exited." in err(io)


async def test_protected_deploy_stops_at_approval(tmp_path: Path) -> None:
    signed_in(tmp_path)
    seen: list[httpx.Request] = []
    handler = api({
        ("POST", f"{ENV}/deployments"):
            httpx.Response(202, json={"id": "d1", "status": "pending_approval"}),
    }, seen)  # fmt: skip
    io = make_io(tmp_path, handler)
    assert await run(["deploy", "web", "production", "--build", "b1", "--wait"], io) == 0
    assert "approve it in Nimbora" in err(io)


async def test_rollback_by_version_and_api_errors(tmp_path: Path) -> None:
    signed_in(tmp_path)
    seen: list[httpx.Request] = []
    handler = api({
        ("GET", f"{ENV}/releases"): {"items": [{"id": "r2", "version": 2}, {"id": "r1", "version": 1}]},
        ("POST", f"{ENV}/deployments"): httpx.Response(409, json={
            "title": "Conflict", "detail": "Another deployment for this environment is pending."}),
    }, seen)  # fmt: skip
    io = make_io(tmp_path, handler)
    assert await run(["rollback", "web", "production", "--release", "v1"], io) == 1
    assert json.loads(seen[-1].content) == {"release_id": "r1"}
    assert "Another deployment for this environment is pending." in err(io)
    io = make_io(tmp_path, handler)
    assert await run(["rollback", "web", "production", "--release", "7"], io) == 1
    assert "No release v7" in err(io)


async def test_secret_values_come_from_stdin_not_arguments(tmp_path: Path) -> None:
    signed_in(tmp_path)
    seen: list[httpx.Request] = []

    def put(r: httpx.Request) -> dict[str, Any]:
        body = json.loads(r.content)
        return {"name": "API_KEY", "secret": body["secret"], "value": None}

    handler = api({("PUT", f"{ENV}/variables/API_KEY"): put}, seen)
    io = make_io(tmp_path, handler)
    argv = ["vars", "set", "web", "production", "API_KEY", "--secret", "--value", "x"]
    assert await run(argv, io) == 1
    assert "not --value" in err(io)
    assert seen == []
    io = make_io(tmp_path, handler, stdin="s3cret-value\n")
    assert await run(["vars", "set", "web", "production", "API_KEY", "--secret"], io) == 0
    assert json.loads(seen[0].content) == {"value": "s3cret-value", "secret": True}
    assert "s3cret-value" not in out(io) + err(io)


async def test_tables_json_and_escaped_path_segments(tmp_path: Path) -> None:
    signed_in(tmp_path)
    seen: list[httpx.Request] = []
    builds = {"items": [{"id": "b1", "status": "failed", "commit_sha": "abcdef1234", "created_at":
                         "2027-01-01T10:00:00Z", "error": "npm failed"}]}  # fmt: skip
    handler = api({("GET", "/api/v1/orgs/acme/projects/web/builds"): builds}, seen)
    io = make_io(tmp_path, handler)
    assert await run(["builds", "list", "web"], io) == 0
    lines = out(io).splitlines()
    assert lines[0].split() == ["BUILD", "STATUS", "COMMIT", "CREATED", "(UTC)", "ERROR"]
    assert "abcdef12" in lines[1]
    assert "npm failed" in lines[1]
    io = make_io(tmp_path, handler)
    assert await run(["builds", "list", "web", "--json"], io) == 0
    assert json.loads(out(io))[0]["id"] == "b1"
    io = make_io(tmp_path, handler)
    assert await run(["status", "web/../x", "production"], io) == 1
    assert seen[-1].url.raw_path.startswith(b"/api/v1/orgs/acme/projects/web%2F..%2Fx/")


async def test_redirects_are_not_followed(tmp_path: Path) -> None:
    signed_in(tmp_path)
    seen: list[httpx.Request] = []
    handler = api({("GET", "/api/v1/orgs"): httpx.Response(
        302, headers={"location": "https://evil.example.com/"})}, seen)  # fmt: skip
    io = make_io(tmp_path, handler)
    assert await run(["whoami"], io) == 1
    assert "redirect" in err(io)
    assert len(seen) == 1


async def test_login_checks_the_organization(tmp_path: Path) -> None:
    io = make_io(tmp_path, api({("GET", "/api/v1/orgs"): ORGS}, []))
    assert await run(["login", "--url", "https://n.example.com", "--org", "globex"], io) == 1
    assert "no access to the organization 'globex'" in err(io)
    assert not (tmp_path / "config.json").exists()


async def test_usage_errors(tmp_path: Path) -> None:
    io = make_io(tmp_path, api({}, []))
    assert await run(["deploy", "web"], io) == 2
    signed_in(tmp_path)
    config.save(
        {"NIMBORA_CONFIG": str(tmp_path / "config.json")},
        config.Config(url="https://n.example.com", token=TOKEN),
    )
    io = make_io(tmp_path, api({}, []))
    assert await run(["projects"], io) == 1
    assert "No organization" in err(io)


async def test_read_commands_render(tmp_path: Path) -> None:
    signed_in(tmp_path)
    seen: list[httpx.Request] = []
    base = "/api/v1/orgs/acme/projects"
    logs = iter([
        {"content": "step 1\n", "offset": 0, "next_offset": 7, "complete": False},
        {"content": "", "offset": 7, "next_offset": 7, "complete": False},
        {"content": "done\n", "offset": 7, "next_offset": 12, "complete": True},
    ])  # fmt: skip
    handler = api({
        ("GET", base): {"items": [{"slug": "web", "name": "Web"}]},
        ("GET", f"{base}/web/environments"): {"items": [
            {"name": "production", "kind": "production", "protected": True}]},
        ("POST", f"{base}/web/builds"): httpx.Response(202, json={"id": "b9", "status": "queued"}),
        ("GET", f"{base}/web/builds/b9/logs"): lambda _r: next(logs),
        ("GET", f"{base}/web/builds/b9"): {"id": "b9", "status": "failed", "error": "exit 1"},
        ("GET", f"{ENV}/status"): {
            "target": "aws", "target_region": "eu-west-1", "url": "https://x", "deployments_enabled": False,
            "reason": "No agent.", "live_release": {"version": 3, "commit_sha": "abcdef123"},
            "last_deployment": {"kind": "deploy", "release_version": 3, "status": "failed", "error": "boom"}},
        ("GET", f"{ENV}/releases"): {"items": [{"id": "r3", "version": 3, "commit_sha": None,
                                                "created_at": "2027-01-01T00:00:00Z"}]},
        ("GET", f"{ENV}/deployments"): {"items": [{"id": "d1", "kind": "deploy", "release_version": 3,
                                                   "status": "failed", "created_at": "2027-01-01T00:00:00Z",
                                                   "error": "boom"}]},
        ("GET", f"{ENV}/variables"): {"variables": [{"name": "A", "secret": False, "value": "1"},
                                                    {"name": "B", "secret": True, "value": None}]},
        ("DELETE", f"{ENV}/variables/A"): httpx.Response(204),
        ("GET", f"{ENV}/logs"): {"available": True, "truncated": True, "lines": [
            {"time": "2027-01-01T00:00:01.5Z", "stream": "stdout", "message": "hello"}]},
        ("GET", "/api/v1/orgs"): ORGS,
    }, seen)  # fmt: skip

    async def go(*argv: str) -> tuple[int, str, str]:
        io = make_io(tmp_path, handler)
        code = await run(list(argv), io)
        return code, out(io), err(io)

    assert "web" in (await go("projects"))[1]
    assert "yes" in (await go("envs", "web"))[1]
    assert json.loads((await go("orgs", "--json"))[1])[0]["slug"] == "acme"
    code, o, e = await go("builds", "start", "web", "--follow")
    assert (code, o) == (3, "step 1\ndone\nb9\n")
    assert "exit 1" in e
    code, o, _ = await go("status", "web", "production")
    assert "Target:  aws (eu-west-1)" in o
    assert "Live:    v3 (abcdef12)" in o
    assert "Last:    deploy of v3: failed (boom)" in o
    assert "Deployments are not possible: No agent." in o
    assert "v3" in (await go("releases", "web", "production"))[1]
    assert "boom" in (await go("deployments", "web", "production"))[1]
    code, o, _ = await go("vars", "list", "web", "production")
    assert [line.split() for line in o.splitlines()[1:]] == [["A", "1"], ["B", "secret"]]
    assert "Deleted A" in (await go("vars", "unset", "web", "production", "A"))[1]
    code, o, e = await go("logs", "web", "production", "--search", "hel")
    assert o == "2027-01-01 00:00:01 hello\n"
    assert "Older lines exist" in e
    assert seen[-1].url.params["search"] == "hel"
    await go("logs", "web", "production")
    assert "search" not in seen[-1].url.params
