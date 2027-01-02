"""`nimbora`: deploy, roll back, read logs, and manage variables from a terminal or CI.

Authentication is an API token created in the web app (Organization → API tokens). The CLI
can do exactly what the token's scopes allow; approvals stay human (tokens never get them).
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import os
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import IO, Any

import httpx

from nimbora_cli import __version__, config
from nimbora_cli.client import ApiError, Client, seg

EXIT_OK, EXIT_ERROR, EXIT_FAILED = 0, 1, 3
DONE_DEPLOY = ("succeeded", "failed", "rejected", "canceled")
DONE_BUILD = ("succeeded", "failed", "canceled")
MAX_SECRET_BYTES = 32 * 1024


class UsageError(Exception):
    pass


@dataclass
class Io:
    stdout: IO[str] = field(default_factory=lambda: sys.stdout)
    stderr: IO[str] = field(default_factory=lambda: sys.stderr)
    stdin: IO[str] = field(default_factory=lambda: sys.stdin)
    env: Mapping[str, str] = field(default_factory=lambda: dict(os.environ))
    transport: httpx.AsyncBaseTransport | None = None
    poll_seconds: float = 2.0
    prompt_secret: Any = getpass.getpass  # (prompt) -> str; replaced in tests

    def out(self, text: str = "") -> None:
        print(text, file=self.stdout)

    def err(self, text: str) -> None:
        print(text, file=self.stderr)


# ---------------------------------------------------------------- output


def table(io: Io, rows: Sequence[Sequence[object]], headers: Sequence[str]) -> None:
    cells = [[("" if c is None else str(c)) for c in row] for row in rows]
    widths = [max([len(h), *(len(r[i]) for r in cells)]) for i, h in enumerate(headers)]
    io.out("  ".join(h.upper().ljust(w) for h, w in zip(headers, widths, strict=True)).rstrip())
    for r in cells:
        io.out("  ".join(c.ljust(w) for c, w in zip(r, widths, strict=True)).rstrip())


def emit(io: Io, args: argparse.Namespace, data: Any, render: Any) -> None:
    if args.json:
        io.out(json.dumps(data, indent=2, sort_keys=True))
    else:
        render()


def short(value: object, n: int = 8) -> str:
    return str(value or "")[:n]


# ---------------------------------------------------------------- helpers


def _org(args: argparse.Namespace, cfg: config.Config) -> str:
    org = args.org or cfg.org
    if not org:
        raise UsageError("No organization: pass --org, set NIMBORA_ORG, or `nimbora login --org`.")
    return org


def _env_path(args: argparse.Namespace, cfg: config.Config) -> str:
    return f"/orgs/{seg(_org(args, cfg))}/projects/{seg(args.project)}/environments/{seg(args.env)}"


async def _wait_deployment(io: Io, api: Client, path: str, dep: dict[str, Any]) -> int:
    last = dep["status"]
    io.err(f"Deployment {dep['id']}: {last}")
    while dep["status"] not in DONE_DEPLOY:
        if dep["status"] == "pending_approval":
            io.err("Waiting for a person to approve it in Nimbora (protected environment).")
            return EXIT_OK
        await asyncio.sleep(io.poll_seconds)
        dep = await api.get(f"{path}/deployments/{seg(dep['id'])}")
        if dep["status"] != last:
            last = dep["status"]
            io.err(f"Deployment {dep['id']}: {last}")
    if dep["status"] != "succeeded":
        io.err(f"The deployment {dep['status']}: {dep.get('error') or 'no details'}")
        return EXIT_FAILED
    return EXIT_OK


# ---------------------------------------------------------------- commands


async def cmd_login(io: Io, args: argparse.Namespace, cfg: config.Config) -> int:
    url = config.check_url(args.url or cfg.url or "", allow_http=args.allow_http)
    if args.token_stdin:
        token = io.stdin.readline().strip()
    else:
        token = str(io.prompt_secret("API token (input hidden): ")).strip()
    if not token:
        raise UsageError("No token given.")
    async with Client(url, token, transport=io.transport) as api:
        orgs = await api.get("/orgs")  # API tokens belong to one organization
    if args.org and args.org not in {o["slug"] for o in orgs}:
        raise UsageError(f"This token has no access to the organization {args.org!r}.")
    org = args.org or (orgs[0]["slug"] if len(orgs) == 1 else None)
    saved = config.save(
        io.env, config.Config(url=url, token=token, org=org, allow_http=args.allow_http)
    )
    io.out(f"Signed in to {url}." + (f" Organization: {org}." if org else ""))
    io.out(f"Saved to {saved} (readable only by you).")
    return EXIT_OK


async def cmd_logout(io: Io, args: argparse.Namespace, cfg: config.Config) -> int:
    config.save(io.env, config.Config(url=cfg.url, org=cfg.org, allow_http=cfg.allow_http))
    io.out("Removed the stored token. Revoke it in Nimbora if it may have leaked.")
    return EXIT_OK


async def cmd_whoami(io: Io, args: argparse.Namespace, cfg: config.Config, api: Client) -> int:
    """What the token can do: its organization, the creator's role, and its permissions."""
    orgs = await api.get("/orgs")

    def render() -> None:
        for o in orgs:
            io.out(f"{o['slug']} on {cfg.url}: role {o['role']}")
            io.out(f"  permissions: {', '.join(o['permissions']) or 'none'}")

    emit(io, args, orgs, render)
    return EXIT_OK


async def cmd_orgs(io: Io, args: argparse.Namespace, cfg: config.Config, api: Client) -> int:
    orgs = await api.get("/orgs")
    emit(io, args, orgs, lambda: table(
        io, [(o["slug"], o["name"], o["role"]) for o in orgs], ["org", "name", "role"]
    ))  # fmt: skip
    return EXIT_OK


async def cmd_projects(io: Io, args: argparse.Namespace, cfg: config.Config, api: Client) -> int:
    page = await api.get(f"/orgs/{seg(_org(args, cfg))}/projects", limit=args.limit)
    items = page["items"]
    emit(io, args, items, lambda: table(
        io, [(p["slug"], p["name"]) for p in items], ["project", "name"]
    ))  # fmt: skip
    return EXIT_OK


async def cmd_envs(io: Io, args: argparse.Namespace, cfg: config.Config, api: Client) -> int:
    page = await api.get(f"/orgs/{seg(_org(args, cfg))}/projects/{seg(args.project)}/environments")
    items = page["items"] if isinstance(page, dict) else page
    emit(io, args, items, lambda: table(
        io, [(e["name"], e["kind"], "yes" if e["protected"] else "") for e in items],
        ["environment", "kind", "protected"],
    ))  # fmt: skip
    return EXIT_OK


def _builds_path(args: argparse.Namespace, cfg: config.Config) -> str:
    return f"/orgs/{seg(_org(args, cfg))}/projects/{seg(args.project)}/builds"


async def cmd_builds_list(io: Io, args: argparse.Namespace, cfg: config.Config, api: Client) -> int:
    items = (await api.get(_builds_path(args, cfg), limit=args.limit))["items"]
    emit(io, args, items, lambda: table(
        io, [(b["id"], b["status"], short(b.get("commit_sha")), b["created_at"][:19],
              (b.get("error") or "")[:60]) for b in items],
        ["build", "status", "commit", "created (utc)", "error"],
    ))  # fmt: skip
    return EXIT_OK


async def _follow_log(
    io: Io, api: Client, path: str, build_id: str, follow: bool
) -> dict[str, Any]:
    offset = 0
    while True:
        page = await api.get(f"{path}/{seg(build_id)}/logs", offset=offset)
        if page["content"]:
            io.stdout.write(page["content"])
            io.stdout.flush()
        offset = page["next_offset"]
        if page["complete"] or not follow:
            break
        if not page["content"]:
            await asyncio.sleep(io.poll_seconds)
    build: dict[str, Any] = await api.get(f"{path}/{seg(build_id)}")
    return build


async def cmd_builds_log(io: Io, args: argparse.Namespace, cfg: config.Config, api: Client) -> int:
    build = await _follow_log(io, api, _builds_path(args, cfg), args.build, args.follow)
    return EXIT_FAILED if args.follow and build["status"] != "succeeded" else EXIT_OK


async def cmd_builds_start(
    io: Io, args: argparse.Namespace, cfg: config.Config, api: Client
) -> int:
    path = _builds_path(args, cfg)
    build = await api.post(path)
    io.err(f"Build {build['id']}: {build['status']}")
    if not (args.wait or args.follow):
        emit(io, args, build, lambda: io.out(build["id"]))
        return EXIT_OK
    if args.follow:
        build = await _follow_log(io, api, path, build["id"], True)
    while build["status"] not in DONE_BUILD:
        await asyncio.sleep(io.poll_seconds)
        build = await api.get(f"{path}/{seg(build['id'])}")
    io.err(f"Build {build['id']}: {build['status']}")
    emit(io, args, build, lambda: io.out(build["id"]))
    if build["status"] != "succeeded":
        io.err(build.get("error") or "The build did not succeed.")
        return EXIT_FAILED
    return EXIT_OK


async def cmd_status(io: Io, args: argparse.Namespace, cfg: config.Config, api: Client) -> int:
    s = await api.get(f"{_env_path(args, cfg)}/status")

    def render() -> None:
        live = s.get("live_release")
        last = s.get("last_deployment")
        io.out(
            f"Target:  {s['target']}"
            + (f" ({s['target_region']})" if s.get("target_region") else "")
        )
        io.out(f"URL:     {s['url'] or '-'}")
        if live:
            io.out(f"Live:    v{live['version']} ({short(live.get('commit_sha'))})")
        else:
            io.out("Live:    nothing deployed")
        if last:
            io.out(f"Last:    {last['kind']} of v{last['release_version']}: {last['status']}"
                   + (f" ({last['error']})" if last.get("error") else ""))  # fmt: skip
        if not s["deployments_enabled"]:
            io.out(f"Deployments are not possible: {s.get('reason')}")

    emit(io, args, s, render)
    return EXIT_OK


async def cmd_releases(io: Io, args: argparse.Namespace, cfg: config.Config, api: Client) -> int:
    path = _env_path(args, cfg)
    items = (await api.get(f"{path}/releases", limit=args.limit))["items"]
    emit(io, args, items, lambda: table(
        io, [(f"v{r['version']}", r["id"], short(r.get("commit_sha")), r["created_at"][:19])
             for r in items], ["release", "id", "commit", "created (utc)"],
    ))  # fmt: skip
    return EXIT_OK


async def cmd_deployments(io: Io, args: argparse.Namespace, cfg: config.Config, api: Client) -> int:
    items = (await api.get(f"{_env_path(args, cfg)}/deployments", limit=args.limit))["items"]
    emit(io, args, items, lambda: table(
        io, [(d["id"], d["kind"], f"v{d['release_version']}", d["status"], d["created_at"][:19],
              (d.get("error") or "")[:60]) for d in items],
        ["deployment", "kind", "release", "status", "created (utc)", "error"],
    ))  # fmt: skip
    return EXIT_OK


async def cmd_deploy(io: Io, args: argparse.Namespace, cfg: config.Config, api: Client) -> int:
    path = _env_path(args, cfg)
    dep = await api.post(f"{path}/deployments", {"build_id": args.build})
    emit(io, args, dep, lambda: io.out(dep["id"]))
    return await _wait_deployment(io, api, path, dep) if args.wait else EXIT_OK


async def cmd_rollback(io: Io, args: argparse.Namespace, cfg: config.Config, api: Client) -> int:
    path = _env_path(args, cfg)
    release_id = args.release
    version = args.release.removeprefix("v")
    if version.isdigit():  # a version number: look it up among recent releases
        items = (await api.get(f"{path}/releases", limit=100))["items"]
        match = [r for r in items if r["version"] == int(version)]
        if not match:
            raise UsageError(f"No release v{version} among this environment's last 100 releases.")
        release_id = match[0]["id"]
    dep = await api.post(f"{path}/deployments", {"release_id": release_id})
    emit(io, args, dep, lambda: io.out(dep["id"]))
    return await _wait_deployment(io, api, path, dep) if args.wait else EXIT_OK


async def cmd_vars_list(io: Io, args: argparse.Namespace, cfg: config.Config, api: Client) -> int:
    data = await api.get(f"{_env_path(args, cfg)}/variables")
    items = data["variables"]
    emit(io, args, data, lambda: table(
        io, [(v["name"], "secret" if v["secret"] else v["value"]) for v in items],
        ["name", "value"],
    ))  # fmt: skip
    return EXIT_OK


async def cmd_vars_set(io: Io, args: argparse.Namespace, cfg: config.Config, api: Client) -> int:
    if args.value is not None and args.secret:
        raise UsageError("Secret values are read from stdin or a hidden prompt, not --value.")
    if args.value is not None:
        value = args.value
    elif not io.stdin.isatty():
        value = io.stdin.read(MAX_SECRET_BYTES + 1)
        value = value[:-1] if value.endswith("\n") else value
    else:
        value = str(io.prompt_secret(f"Value for {args.name} (input hidden): "))
    if len(value.encode()) > MAX_SECRET_BYTES:
        raise UsageError("Values are at most 32 KiB.")
    v = await api.request(
        "PUT", f"{_env_path(args, cfg)}/variables/{seg(args.name)}",
        json={"value": value, "secret": args.secret},
    )  # fmt: skip
    emit(io, args, v, lambda: io.out(
        f"Set {v['name']}{' (secret)' if v['secret'] else ''}. It applies from the next deployment."
    ))  # fmt: skip
    return EXIT_OK


async def cmd_vars_unset(io: Io, args: argparse.Namespace, cfg: config.Config, api: Client) -> int:
    await api.request("DELETE", f"{_env_path(args, cfg)}/variables/{seg(args.name)}")
    if not args.json:
        io.out(f"Deleted {args.name}. It applies from the next deployment.")
    return EXIT_OK


async def cmd_logs(io: Io, args: argparse.Namespace, cfg: config.Config, api: Client) -> int:
    data = await api.get(
        f"{_env_path(args, cfg)}/logs", range=args.since, limit=args.limit,
        search=args.search or None,
    )  # fmt: skip

    def render() -> None:
        if not data["available"]:
            io.err(data.get("reason") or "No logs available.")
            return
        for line in data["lines"]:
            io.out(f"{line['time'][:19].replace('T', ' ')} {line['message']}")
        if data.get("truncated"):
            io.err("(Older lines exist; use --limit or --since.)")

    emit(io, args, data, render)
    return EXIT_OK


# ---------------------------------------------------------------- parser


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="nimbora", description=__doc__.split("\n")[0])
    p.add_argument("--version", action="version", version=f"nimbora {__version__}")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--org", help="organization (default: from login or NIMBORA_ORG)")
    common.add_argument("--json", action="store_true", help="print JSON")
    sub = p.add_subparsers(dest="command", required=True, metavar="COMMAND")

    def cmd(name: str, fn: Any, help_: str, parent: Any = sub) -> argparse.ArgumentParser:
        c: argparse.ArgumentParser = parent.add_parser(name, parents=[common], help=help_)
        c.set_defaults(fn=fn)
        return c

    def env_args(c: argparse.ArgumentParser) -> None:
        c.add_argument("project")
        c.add_argument("env")

    def limit(c: argparse.ArgumentParser, default: int = 20) -> None:
        c.add_argument("--limit", type=int, default=default, choices=range(1, 101),
                       metavar="1-100")  # fmt: skip

    c = cmd("login", cmd_login, "store a URL and API token")
    c.add_argument("--url", help="the Nimbora URL, e.g. https://nimbora.example.com")
    c.add_argument("--token-stdin", action="store_true", help="read the token from stdin")
    c.add_argument("--allow-http", action="store_true", help=argparse.SUPPRESS)
    cmd("logout", cmd_logout, "remove the stored token")
    cmd("whoami", cmd_whoami, "show who the token belongs to")
    cmd("orgs", cmd_orgs, "list organizations")
    limit(cmd("projects", cmd_projects, "list projects"))
    cmd("envs", cmd_envs, "list a project's environments").add_argument("project")

    builds = sub.add_parser("builds", help="list, start, and read builds")
    bsub = builds.add_subparsers(dest="builds_command", required=True, metavar="ACTION")
    c = cmd("list", cmd_builds_list, "list a project's builds", bsub)
    c.add_argument("project")
    limit(c)
    c = cmd("start", cmd_builds_start, "build the project's current source", bsub)
    c.add_argument("project")
    c.add_argument("--wait", action="store_true", help="wait until it finishes")
    c.add_argument("--follow", action="store_true", help="print the log while it runs")
    c = cmd("log", cmd_builds_log, "print a build's log", bsub)
    c.add_argument("project")
    c.add_argument("build")
    c.add_argument("--follow", action="store_true", help="keep printing until it finishes")

    env_args(cmd("status", cmd_status, "an environment's live release and last deployment"))
    c = cmd("releases", cmd_releases, "an environment's releases")
    env_args(c)
    limit(c)
    c = cmd("deployments", cmd_deployments, "an environment's deployments")
    env_args(c)
    limit(c)
    c = cmd("deploy", cmd_deploy, "deploy a succeeded build")
    env_args(c)
    c.add_argument("--build", required=True, help="build ID")
    c.add_argument("--wait", action="store_true", help="wait until it finishes")
    c = cmd("rollback", cmd_rollback, "roll back to an earlier release")
    env_args(c)
    c.add_argument("--release", required=True, help="release version (v3 or 3) or ID")
    c.add_argument("--wait", action="store_true", help="wait until it finishes")

    vars_ = sub.add_parser("vars", help="environment variables and secrets")
    vsub = vars_.add_subparsers(dest="vars_command", required=True, metavar="ACTION")
    env_args(cmd("list", cmd_vars_list, "list variables (secret values are never shown)", vsub))
    c = cmd("set", cmd_vars_set, "set a variable (value from --value, stdin, or a prompt)", vsub)
    env_args(c)
    c.add_argument("name")
    c.add_argument("--value", help="plain values only; secrets come from stdin or a prompt")
    c.add_argument("--secret", action="store_true", help="store it write-only and encrypted")
    c = cmd("unset", cmd_vars_unset, "delete a variable", vsub)
    env_args(c)
    c.add_argument("name")

    c = cmd("logs", cmd_logs, "the app's recent output")
    env_args(c)
    c.add_argument("--since", default="1h", choices=["15m", "1h", "6h", "24h"])
    c.add_argument("--limit", type=int, default=500, choices=[100, 500, 2000])
    c.add_argument("--search", help="only lines containing this text")
    return p


LOCAL = {cmd_login, cmd_logout}


async def run(argv: Sequence[str], io: Io | None = None) -> int:
    io = io or Io()
    try:
        args = parser().parse_args(list(argv))
    except SystemExit as exc:  # argparse printed the usage
        return int(exc.code or 0)
    try:
        cfg = config.load(io.env)
        if args.fn in LOCAL:
            return int(await args.fn(io, args, cfg))
        if not (cfg.url and cfg.token):
            raise UsageError("Not signed in. Run `nimbora login --url https://…` first.")
        url = config.check_url(cfg.url, allow_http=cfg.allow_http)
        async with Client(url, cfg.token, transport=io.transport) as api:
            return int(await args.fn(io, args, cfg, api))
    except (UsageError, config.ConfigError) as exc:
        io.err(f"nimbora: {exc}")
        return EXIT_ERROR
    except ApiError as exc:
        io.err(f"nimbora: {exc.message}")
        return EXIT_ERROR


def main() -> None:
    try:
        sys.exit(asyncio.run(run(sys.argv[1:])))
    except KeyboardInterrupt:
        sys.exit(130)
