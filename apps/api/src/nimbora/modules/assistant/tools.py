"""The assistant's tool registry (ADR-0003). Every tool is ``read`` or ``propose``.

Tools run on the worker as the person who asked: each needs the permission its API route
needs, checked against that person's permissions (see ``orgs.context_for_user``). Read tools
reuse the API's read code. Propose tools validate the change and store a proposal; nothing
changes until a person approves it (``service.decide``). Tools are bound to the conversation's
environment: no tool takes a project or environment argument.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from nimbora.core.app_sizes import MAX_TASKS, SIZES, AppSize, describe
from nimbora.core.db import utcnow
from nimbora.core.deps import RequestMeta, set_tenant
from nimbora.core.env_names import DATABASE_NAMES, name_problem
from nimbora.core.errors import NimboraError
from nimbora.core.runtime import Runtime
from nimbora.modules.alerts import service as alerts
from nimbora.modules.alerts.rules import SUPPORTED
from nimbora.modules.assistant.apply import apply
from nimbora.modules.assistant.kinds import AUTO_APPROVABLE, KIND_PERMISSION
from nimbora.modules.assistant.models import Proposal
from nimbora.modules.assistant.providers import ToolSpec
from nimbora.modules.audit import service as audit
from nimbora.modules.audit.schemas import Actor
from nimbora.modules.builds import service as builds
from nimbora.modules.costs import service as costs
from nimbora.modules.deployments import service as deployments
from nimbora.modules.identity.schemas import Principal
from nimbora.modules.infra import service as infra
from nimbora.modules.observe.activities import ObserveActivities
from nimbora.modules.observe.workflow_types import ReadRequest
from nimbora.modules.orgs import service as orgs
from nimbora.modules.orgs.permissions import Permission
from nimbora.modules.orgs.schemas import OrgContext
from nimbora.modules.projects import service as projects
from nimbora.modules.scans import service as scans
from nimbora.modules.variables import service as variables

MAX_RESULT_CHARS = 6 * 1024
MAX_PROPOSALS_PER_TURN = 3
MAX_OPEN_PROPOSALS = 20
MAX_PROPOSED_VALUE = 4096
PROPOSAL_TTL = timedelta(hours=24)
INSTANCE_CLASSES = ("db.t4g.micro", "db.t4g.small", "db.t4g.medium")
_META = RequestMeta(request_id=None, ip=None, user_agent=None)


class ToolRefused(Exception):  # noqa: N818 - it is an outcome, not a bug
    """The tool did not run; the message goes back to the model (and into the turn's record)."""


@dataclass
class ToolContext:
    db: AsyncSession
    ctx: OrgContext  # the asker, narrowed to what they could do when they asked
    runtime: Runtime
    project_slug: str
    env_name: str
    project_id: uuid.UUID
    environment_id: uuid.UUID
    conversation_id: uuid.UUID
    turn_id: uuid.UUID
    proposals: list[uuid.UUID] = field(default_factory=list)


@dataclass(frozen=True)
class Outcome:
    content: Any  # sent to the model (after redaction)
    summary: str  # stored with the turn, shown to people
    proposal_id: uuid.UUID | None = None


Run = Callable[[ToolContext, Any], Awaitable[Outcome]]


@dataclass(frozen=True)
class Tool:
    name: str
    kind: Literal["read", "propose"]
    permission: Permission
    description: str
    args: type[BaseModel]
    run: Run

    def spec(self) -> ToolSpec:
        schema = self.args.model_json_schema()
        schema.pop("title", None)
        for prop in schema.get("properties", {}).values():
            prop.pop("title", None)
        return ToolSpec(self.name, self.description, schema)


class _NoArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


Reason = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=1000),
    Field(description="Why this change should fix the problem, for the person who approves it."),
]


def dump(value: Any) -> str:
    """JSON for the model, bounded."""
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json")
    text = json.dumps(value, default=str, separators=(",", ":"))
    if len(text) > MAX_RESULT_CHARS:
        text = text[: MAX_RESULT_CHARS - 40] + "... [truncated]"
    return text


# ---------------------------------------------------------------- read tools


async def _status(t: ToolContext, _: _NoArgs) -> Outcome:
    out = await deployments.environment_status(
        t.db, t.ctx, project_slug=t.project_slug, env_name=t.env_name, settings=t.runtime.settings
    )
    live = out.live_release
    size, tasks, protected = await projects.app_size(t.db, t.ctx.org_id, t.environment_id)
    data = out.model_dump(mode="json")
    data["protected"] = protected
    if out.target == "aws":
        data["app_size"] = describe(size, tasks)
    return Outcome(data, f"live release v{live.version}" if live else "nothing deployed")


async def _deployments(t: ToolContext, _: _NoArgs) -> Outcome:
    page = await deployments.list_deployments(
        t.db, t.ctx, project_slug=t.project_slug, env_name=t.env_name, limit=10, cursor=None
    )
    return Outcome(
        [d.model_dump(mode="json") for d in page.items], f"{len(page.items)} deployments"
    )


async def _releases(t: ToolContext, _: _NoArgs) -> Outcome:
    page = await deployments.list_releases(
        t.db, t.ctx, project_slug=t.project_slug, env_name=t.env_name, limit=10, cursor=None
    )
    status = await deployments.environment_status(
        t.db, t.ctx, project_slug=t.project_slug, env_name=t.env_name, settings=t.runtime.settings
    )
    live = status.live_release.id if status.live_release else None
    items = [{**r.model_dump(mode="json"), "live": r.id == live} for r in page.items]
    return Outcome(items, f"{len(items)} releases")


async def _variables(t: ToolContext, _: _NoArgs) -> Outcome:
    out = await variables.list_variables(
        t.db, t.ctx, project_slug=t.project_slug, env_name=t.env_name,
        settings=t.runtime.settings, needed=[],
    )  # fmt: skip
    items = [
        {
            "name": v.name,
            "secret": v.secret,
            "value": "(secret, not shown)" if v.secret else v.value,
        }
        for v in out.variables
    ]
    return Outcome(items, f"{len(items)} variables (secret values not read)")


class _LogsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    search: Annotated[str, StringConstraints(max_length=100)] = Field(
        default="", description="Only lines containing this text (case-insensitive)."
    )
    minutes: Annotated[int, Field(ge=5, le=60)] = Field(
        default=60, description="How far back to read, in minutes."
    )


async def _observe(t: ToolContext, req: ReadRequest) -> dict[str, Any]:
    try:
        return await ObserveActivities(t.runtime).collect(req)
    except Exception as exc:  # agent or AWS trouble: tell the model, do not fail the turn
        raise ToolRefused("Nimbora could not read this right now.") from exc


async def _logs(t: ToolContext, a: _LogsArgs) -> Outcome:
    data = await _observe(t, ReadRequest(
        kind="logs", org_id=str(t.ctx.org_id), environment_id=str(t.environment_id),
        result_key="", since_seconds=a.minutes * 60, limit=200, search=a.search.strip(),
    ))  # fmt: skip
    if not data.get("available"):
        return Outcome(data, f"no logs: {data.get('reason')}")
    lines = data.get("lines") or []
    # Newest lines matter most: keep the tail within the result budget.
    kept: list[str] = []
    size = 0
    for line in reversed(lines):
        text = f"{line.get('time', '')} {line.get('stream', '')} {line.get('message', '')}"
        size += len(text) + 1
        if size > MAX_RESULT_CHARS - 200:
            break
        kept.append(text)
    kept.reverse()
    return Outcome(
        {"source": data.get("source"), "lines": kept, "omitted": len(lines) - len(kept)},
        f"{len(kept)} log lines",
    )


async def _metrics(t: ToolContext, _: _NoArgs) -> Outcome:
    data = await _observe(t, ReadRequest(
        kind="metrics", org_id=str(t.ctx.org_id), environment_id=str(t.environment_id),
        result_key="", window_seconds=3600,
    ))  # fmt: skip
    if not data.get("available"):
        return Outcome(data, f"no metrics: {data.get('reason')}")
    series = []
    for s in data.get("series") or []:
        values = [float(p[1]) for p in s.get("points") or []]
        series.append({
            "name": s.get("name"), "label": s.get("label"), "unit": s.get("unit"),
            "latest": values[-1] if values else None, "max": max(values) if values else None,
            "average": round(sum(values) / len(values), 3) if values else None,
            "points": len(values),
        })  # fmt: skip
    out = {"source": data.get("source"), "window": "1h", "series": series,
           "current": data.get("current")}  # fmt: skip
    return Outcome(out, f"{len(series)} metric series" if series else "current usage")


async def _alerts(t: ToolContext, _: _NoArgs) -> Outcome:
    out = await alerts.list_alerts(
        t.db, t.ctx, project_slug=t.project_slug, env_name=t.env_name, settings=t.runtime.settings
    )
    data = out.model_dump(mode="json")
    data["events"] = data["events"][:10]
    for rule in data["rules"]:
        rule.pop("channel_ids", None)
    firing = sum(1 for r in out.rules if r.state == "firing")
    return Outcome(data, f"{len(out.rules)} rules, {firing} firing")


async def _vulnerabilities(t: ToolContext, _: _NoArgs) -> Outcome:
    build_id = await deployments.live_build_id(t.db, t.ctx.org_id, t.environment_id)
    if build_id is None:
        return Outcome({"scan": None, "reason": "Nothing is deployed here."}, "nothing deployed")
    try:
        scan = await scans.get_scan(t.db, t.ctx, project_slug=t.project_slug, build_id=build_id)
    except NimboraError:
        return Outcome({"scan": None, "reason": "The live release was not scanned."}, "no scan")
    data = scan.model_dump(mode="json")
    data["findings"] = data["findings"][:15]
    return Outcome(data, f"{scan.critical} critical, {scan.high} high")


async def _costs(t: ToolContext, _: _NoArgs) -> Outcome:
    out = await costs.environment_costs(
        t.db, t.ctx, project_slug=t.project_slug, env_name=t.env_name
    )
    data = out.model_dump(mode="json")
    data["daily"] = data["daily"][-14:]
    return Outcome(
        data, f"{out.month_to_date:.2f} {out.currency} this month" if out.available else "no costs"
    )


async def _database(t: ToolContext, _: _NoArgs) -> Outcome:
    info = await infra.database_summary(t.db, t.ctx.org_id, t.environment_id)
    if info is None:
        return Outcome({"database": None}, "no database")
    return Outcome(info, f"{info.get('instance_class')}, {info.get('storage_gb')} GB")


async def _builds(t: ToolContext, _: _NoArgs) -> Outcome:
    page = await builds.list_builds(t.db, t.ctx, project_slug=t.project_slug, limit=10, cursor=None)
    items = [
        {"id": str(b.id), "status": b.status, "trigger": b.trigger, "ref": b.ref,
         "commit_sha": b.commit_sha, "error": b.error, "runtime": b.spec.runtime,
         "created_at": b.created_at.isoformat()}
        for b in page.items
    ]  # fmt: skip
    failed = sum(1 for b in page.items if b.status == "failed")
    return Outcome(items, f"{len(items)} builds, {failed} failed")


class _BuildLogArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    build_id: uuid.UUID | None = Field(
        default=None, description="A build ID; omit for the newest failed build."
    )


async def _build_log(t: ToolContext, a: _BuildLogArgs) -> Outcome:
    build_id = a.build_id
    if build_id is None:
        page = await builds.list_builds(
            t.db, t.ctx, project_slug=t.project_slug, limit=20, cursor=None
        )
        build_id = next((b.id for b in page.items if b.status == "failed"), None)
        if build_id is None:
            return Outcome({"log": None, "reason": "No recent failed builds."}, "no failed builds")
    tail = await builds.log_tail(
        t.db, t.ctx.org_id, build_id, t.runtime.artifacts, MAX_RESULT_CHARS - 600
    )
    if tail is None or tail[0] != t.project_id:
        raise ToolRefused("There is no such build in this project.")
    _, status, error, text = tail
    return Outcome(
        {"build_id": str(build_id), "status": status, "error": error, "log_tail": text},
        f"{len(text)} characters of build log",
    )


async def _plans(t: ToolContext, _: _NoArgs) -> Outcome:
    items = await infra.environment_plans(t.db, t.ctx.org_id, t.environment_id)
    failed = sum(1 for p in items if p["status"] == "failed")
    return Outcome(items, f"{len(items)} plans, {failed} failed")


# ---------------------------------------------------------------- propose tools


async def _propose(t: ToolContext, kind: str, payload: dict[str, Any], reason: str) -> Outcome:
    if len(t.proposals) >= MAX_PROPOSALS_PER_TURN:
        raise ToolRefused(f"At most {MAX_PROPOSALS_PER_TURN} proposals per question.")
    open_count = (
        await t.db.execute(
            select(func.count()).select_from(Proposal).where(
                Proposal.org_id == t.ctx.org_id, Proposal.environment_id == t.environment_id,
                Proposal.status == "open", Proposal.expires_at > utcnow(),
            )
        )
    ).scalar_one()  # fmt: skip
    if open_count >= MAX_OPEN_PROPOSALS:
        raise ToolRefused("This environment has too many open proposals. Ask a person to decide.")
    row = Proposal(
        org_id=t.ctx.org_id, project_id=t.project_id, environment_id=t.environment_id,
        conversation_id=t.conversation_id, turn_id=t.turn_id, kind=kind, payload=payload,
        reason=reason[:1000], status="open", result={},
        proposed_for_user_id=t.ctx.principal.user_id, expires_at=utcnow() + PROPOSAL_TTL,
    )  # fmt: skip
    t.db.add(row)
    await t.db.flush()
    audit.record(
        t.db, meta=_META,
        actor=Actor(type="agent", id=t.turn_id, on_behalf_of_user_id=t.ctx.principal.user_id),
        action="ai.propose", org_id=t.ctx.org_id, target_type="ai_proposal", target_id=row.id,
        metadata={"kind": kind, "environment": t.env_name,
                  **{k: v for k, v in payload.items() if k != "value"}},  # never the value
    )  # fmt: skip
    t.proposals.append(row.id)
    pid, label = row.id, kind.replace("_", " ")
    await t.db.commit()
    await set_tenant(t.db, t.ctx.org_id)
    auto = await _auto_approve(t, pid)
    if auto is None:
        return Outcome(
            {"proposal_id": str(pid), "status": "open",
             "note": "Nothing has changed. A person must approve this proposal in Nimbora."},
            f"proposed {label}", pid,
        )  # fmt: skip
    ok, detail = auto
    if ok:
        return Outcome(
            {"proposal_id": str(pid), "status": "approved", "auto_approved": True,
             "note": "The organization's policy approved this automatically; it was applied.",
             "result": detail},
            f"proposed {label}; auto-approved and applied", pid,
        )  # fmt: skip
    return Outcome(
        {"proposal_id": str(pid), "status": "open",
         "note": "The organization's policy allows auto-approval, but the change failed its "
                 f"checks: {detail}. Nothing changed; a person can approve it later."},
        f"proposed {label}; auto-approval failed", pid,
    )  # fmt: skip


async def _auto_approve(t: ToolContext, pid: uuid.UUID) -> tuple[bool, Any] | None:
    """Apply a just-made proposal if the organization's policy allows it: only low-risk kinds,
    never in protected environments, and only if the asker may make the change. The change is
    made (and audited) as the assistant acting for the asker. None if not allowed."""
    row = await t.db.get(Proposal, pid)
    if row is None or row.kind not in AUTO_APPROVABLE:
        return None
    if row.kind not in await orgs.ai_auto_approve(t.db, t.ctx.org_id):
        return None
    if not t.ctx.can(KIND_PERMISSION[row.kind]):
        return None
    _, _, protected = await projects.app_size(t.db, t.ctx.org_id, t.environment_id)
    if protected:
        return None
    agent = Principal(kind="agent", user_id=t.ctx.principal.user_id, credential_id=t.turn_id,
                      token_org_id=t.ctx.org_id)  # fmt: skip
    ctx = OrgContext(
        org_id=t.ctx.org_id, org_slug=t.ctx.org_slug, org_name=t.ctx.org_name, role=t.ctx.role,
        permissions=t.ctx.permissions, principal=agent,
    )  # fmt: skip
    kind = row.kind
    row.status, row.auto_approved, row.decided_at = "approved", True, utcnow()
    audit.record(
        t.db, meta=_META, actor=agent.actor(), action="ai.proposal.auto_approve",
        org_id=ctx.org_id, target_type="ai_proposal", target_id=pid, metadata={"kind": row.kind},
    )  # fmt: skip
    await t.db.flush()
    try:
        result = await apply(
            t.db, ctx, row, project_slug=t.project_slug, env_name=t.env_name,
            settings=t.runtime.settings, meta=_META, temporal=t.runtime.temporal,
        )  # fmt: skip
    except NimboraError as exc:
        await t.db.rollback()
        await set_tenant(t.db, ctx.org_id)
        failed = await t.db.get(Proposal, pid)
        if failed is not None:
            failed.error = str(exc)[:500]
        audit.record(
            t.db, meta=_META, actor=agent.actor(), action="ai.proposal.auto_approve",
            org_id=ctx.org_id, target_type="ai_proposal", target_id=pid, outcome="failure",
            metadata={"kind": kind, "error": type(exc).__name__},
        )  # fmt: skip
        await t.db.commit()
        return False, str(exc)[:300]
    await set_tenant(t.db, ctx.org_id)
    done = await t.db.get(Proposal, pid)
    if done is not None:
        done.result = result
    await t.db.commit()
    return True, result


async def _variable(t: ToolContext, name: str) -> tuple[bool, str | None] | None:
    return await variables.current(t.db, t.ctx.org_id, t.environment_id, name)


VarName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]


class _SetVariableArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: VarName = Field(description="UPPER_SNAKE_CASE variable name.")
    value: Annotated[str, StringConstraints(max_length=MAX_PROPOSED_VALUE)]
    reason: Reason


async def _set_variable(t: ToolContext, a: _SetVariableArgs) -> Outcome:
    problem = name_problem(a.name)
    if problem:
        raise ToolRefused(problem)
    if "\x00" in a.value:
        raise ToolRefused("Values cannot contain NUL characters.")
    if a.name in DATABASE_NAMES and await infra.has_database(t.db, t.ctx.org_id, t.environment_id):
        raise ToolRefused(f"{a.name} is set by Nimbora for this environment's database.")
    current = await _variable(t, a.name)
    if current is not None and current[0]:
        raise ToolRefused(f"{a.name} is a secret. Only a person can change secrets.")
    if current is not None and current[1] == a.value:
        raise ToolRefused(f"{a.name} already has that value.")
    payload = {"name": a.name, "value": a.value,
               "previous": current[1] if current is not None else None}  # fmt: skip
    return await _propose(t, "set_variable", payload, a.reason)


class _DeleteVariableArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: VarName
    reason: Reason


async def _delete_variable(t: ToolContext, a: _DeleteVariableArgs) -> Outcome:
    current = await _variable(t, a.name)
    if current is None:
        raise ToolRefused(f"There is no variable {a.name} in this environment.")
    return await _propose(t, "delete_variable", {"name": a.name, "secret": current[0]}, a.reason)


class _RollbackArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: Annotated[int, Field(ge=1, description="The release version to go back to.")]
    reason: Reason


async def _rollback(t: ToolContext, a: _RollbackArgs) -> Outcome:
    release = await deployments.release_by_version(t.db, t.ctx.org_id, t.environment_id, a.version)
    if release is None:
        raise ToolRefused(f"This environment has no release v{a.version}.")
    status = await deployments.environment_status(
        t.db, t.ctx, project_slug=t.project_slug, env_name=t.env_name, settings=t.runtime.settings
    )
    if status.live_release is not None and status.live_release.id == release.id:
        raise ToolRefused(f"v{a.version} is already live.")
    live = status.live_release
    payload = {
        "release_id": str(release.id), "version": release.version,
        "commit_sha": release.commit_sha, "from_version": live.version if live else None,
    }  # fmt: skip
    return await _propose(t, "rollback", payload, a.reason)


class _DatabaseArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    instance_class: Literal["db.t4g.micro", "db.t4g.small", "db.t4g.medium"]
    storage_gb: Annotated[int | None, Field(ge=20, le=1000)] = Field(
        default=None, description="New storage in GB (it can only grow). Omit to keep it."
    )
    reason: Reason


async def _database_size(t: ToolContext, a: _DatabaseArgs) -> Outcome:
    info = await infra.database_summary(t.db, t.ctx.org_id, t.environment_id)
    if info is None or info.get("status") != "ready":
        raise ToolRefused("This environment has no ready database.")
    current_storage = int(info.get("storage_gb") or 20)  # type: ignore[call-overload]
    storage = a.storage_gb or current_storage
    if storage < current_storage:
        raise ToolRefused("Database storage can grow but not shrink.")
    if a.instance_class == info.get("instance_class") and storage == current_storage:
        raise ToolRefused("The database already has that size.")
    payload = {
        "instance_class": a.instance_class, "storage_gb": storage,
        "engine_version": str(info.get("engine_version") or "17"),
        "previous": {"instance_class": info.get("instance_class"), "storage_gb": current_storage},
    }  # fmt: skip
    return await _propose(t, "database_size", payload, a.reason)


class _AlertRuleArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    metric: Literal["down", "cpu", "memory", "errors_5xx", "latency", "cost", "vulnerabilities"]
    threshold: Annotated[float, Field(ge=0, le=1e9)] = Field(
        default=0, description="cpu/memory: percent; latency: seconds; cost: money; else count."
    )
    duration_minutes: Annotated[int, Field(ge=1, le=60)] = 5
    notify: bool = Field(
        default=True, description="Send to the organization's enabled notification channels."
    )
    reason: Reason


async def _alert_rule(t: ToolContext, a: _AlertRuleArgs) -> Outcome:
    target = await alerts.target_kind(t.db, t.ctx.org_id, t.environment_id)
    if a.metric not in SUPPORTED[target]:
        raise ToolRefused(f"{a.metric} cannot be measured for this environment.")
    channels: list[dict[str, str]] = []
    if a.notify:
        listed = await alerts.list_channels(t.db, t.ctx, t.runtime.settings)
        channels = [{"id": str(c.id), "name": c.name} for c in listed.channels if c.enabled][:10]
    payload = {
        "name": a.name, "metric": a.metric, "threshold": 0 if a.metric == "down" else a.threshold,
        "duration_minutes": a.duration_minutes, "channel_ids": [c["id"] for c in channels],
        "channels": [c["name"] for c in channels],
    }  # fmt: skip
    return await _propose(t, "create_alert_rule", payload, a.reason)


class _AppSizeArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    size: AppSize = Field(
        description="small 0.25 vCPU/512 MiB, medium 0.5/1024, large 1/2048, xlarge 2/4096."
    )
    tasks: Annotated[int, Field(ge=1, le=MAX_TASKS)] = Field(
        default=1, description="How many copies of the app run behind the load balancer."
    )
    reason: Reason


async def _app_size(t: ToolContext, a: _AppSizeArgs) -> Outcome:
    kind, _, _ = await infra.environment_target(t.db, t.ctx.org_id, t.environment_id)
    if kind != "aws":
        raise ToolRefused("App sizes apply to environments that run on ECS (AWS) only.")
    size, tasks, _ = await projects.app_size(t.db, t.ctx.org_id, t.environment_id)
    if (a.size, a.tasks) == (size, tasks):
        raise ToolRefused("The app already has that size.")
    cpu, memory = SIZES[a.size]
    payload = {
        "size": a.size, "tasks": a.tasks, "cpu": cpu, "memory_mib": memory,
        "previous": {"size": size, "tasks": tasks},
    }  # fmt: skip
    return await _propose(t, "app_size", payload, a.reason)


# ---------------------------------------------------------------- registry

_P = Permission
REGISTRY: dict[str, Tool] = {
    t.name: t
    for t in (
        Tool("environment_status", "read", _P.ENVIRONMENT_READ,
             "Where the environment runs, its live release, and its last deployment.",
             _NoArgs, _status),
        Tool("list_deployments", "read", _P.ENVIRONMENT_READ,
             "The last 10 deployments and rollbacks, with status and errors.", _NoArgs,
             _deployments),
        Tool("list_releases", "read", _P.ENVIRONMENT_READ,
             "The last 10 releases (versions you can roll back to) and which one is live.",
             _NoArgs, _releases),
        Tool("list_variables", "read", _P.ENVIRONMENT_READ,
             "Environment variable names and plain values. Secret values are never shown.",
             _NoArgs, _variables),
        Tool("read_logs", "read", _P.LOGS_READ,
             "The app's recent output (at most 200 lines of the last hour).", _LogsArgs, _logs),
        Tool("read_metrics", "read", _P.ENVIRONMENT_READ,
             "CPU, memory, requests, and errors over the last hour (or current usage locally).",
             _NoArgs, _metrics),
        Tool("list_alerts", "read", _P.ENVIRONMENT_READ,
             "Alert rules, whether they are firing, and recent alert events.", _NoArgs, _alerts),
        Tool("get_vulnerabilities", "read", _P.PROJECT_READ,
             "The vulnerability scan of the live release's image.", _NoArgs, _vulnerabilities),
        Tool("get_costs", "read", _P.ENVIRONMENT_READ,
             "What the environment cost on AWS this month and last month.", _NoArgs, _costs),
        Tool("get_database", "read", _P.INFRA_READ,
             "The environment's PostgreSQL database: size, storage, version, status.", _NoArgs,
             _database),
        Tool("list_builds", "read", _P.PROJECT_READ,
             "The project's last 10 builds with status and errors (builds are per project).",
             _NoArgs, _builds),
        Tool("read_build_log", "read", _P.PROJECT_READ,
             "The end of a build's log (the newest failed build by default).", _BuildLogArgs,
             _build_log),
        Tool("list_plans", "read", _P.INFRA_READ,
             "The environment's recent infrastructure plans (OpenTofu) with status and errors.",
             _NoArgs, _plans),
        Tool("propose_set_variable", "propose", _P.VARIABLES_WRITE,
             "Propose setting a plain (non-secret) environment variable. A person must approve; "
             "it takes effect on the next deployment.", _SetVariableArgs, _set_variable),
        Tool("propose_delete_variable", "propose", _P.VARIABLES_WRITE,
             "Propose deleting an environment variable. A person must approve.",
             _DeleteVariableArgs, _delete_variable),
        Tool("propose_rollback", "propose", _P.DEPLOYMENT_WRITE,
             "Propose rolling the environment back to an earlier release. A person must approve.",
             _RollbackArgs, _rollback),
        Tool("propose_database_size", "propose", _P.INFRA_WRITE,
             "Propose a different database instance class or more storage. A person must "
             "approve, and the infrastructure plan needs its own approval.", _DatabaseArgs,
             _database_size),
        Tool("propose_alert_rule", "propose", _P.ALERTS_WRITE,
             "Propose an alert rule for this environment (for example when something keeps "
             "failing unnoticed).", _AlertRuleArgs, _alert_rule),
        Tool("propose_app_size", "propose", _P.INFRA_WRITE,
             "Propose a different app size or number of tasks on ECS (changes the AWS bill). "
             "A person must approve; it takes effect on the next deployment.", _AppSizeArgs,
             _app_size),
    )
}  # fmt: skip


def available(ctx: OrgContext) -> list[Tool]:
    """The tools this person may use (the model is not told about the others)."""
    return [t for t in REGISTRY.values() if ctx.can(t.permission)]


async def run(t: ToolContext, name: str, arguments: dict[str, Any] | None) -> Outcome:
    """Run one tool call. Raises ToolRefused with a message for the model."""
    tool = REGISTRY.get(name)
    if tool is None:
        raise ToolRefused(f"There is no tool named {name[:64]!r}.")
    if not t.ctx.can(tool.permission):
        raise ToolRefused(f"The person asking lacks the '{tool.permission.value}' permission.")
    if arguments is None:
        raise ToolRefused("The arguments were not a JSON object.")
    try:
        args = tool.args.model_validate(arguments)
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in e['loc']) or 'arguments'}: {e['msg']}"
            for e in exc.errors(include_input=False)[:5]
        )
        raise ToolRefused(f"Invalid arguments: {problems}") from exc
    try:
        return await tool.run(t, args)
    except NimboraError as exc:
        raise ToolRefused(str(exc)) from exc
