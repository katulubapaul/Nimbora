"""GitHub installations, webhooks, project sources, uploads, and source snapshots."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import anyio
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from nimbora.core.artifacts import ArtifactError, LocalArtifactStore, snapshot_key
from nimbora.core.config import Settings
from nimbora.core.db import utcnow
from nimbora.core.deps import RequestMeta, set_tenant
from nimbora.core.errors import (
    ConflictError,
    ForbiddenError,
    NimboraError,
    NotFoundError,
    UnauthorizedError,
)
from nimbora.core.ids import uuid7
from nimbora.core.logging import get_logger
from nimbora.modules.audit import service as audit
from nimbora.modules.audit.schemas import Actor
from nimbora.modules.identity.schemas import Principal
from nimbora.modules.orgs import service as orgs
from nimbora.modules.orgs.permissions import Permission
from nimbora.modules.orgs.schemas import OrgContext
from nimbora.modules.projects import service as projects
from nimbora.modules.sources.archive import ArchiveError, open_archive
from nimbora.modules.sources.github import GitHubApp, GitHubError, GitHubNotConfiguredError
from nimbora.modules.sources.models import (
    GitHubInstallation,
    ProjectSource,
    SourceSnapshot,
    WebhookDelivery,
)
from nimbora.modules.sources.schemas import (
    GitHubStatusOut,
    InstallationLinked,
    InstallationOut,
    RepositoryOut,
    SnapshotOut,
    SourceOut,
)

_log = get_logger("nimbora.sources")
STATE_TTL_SECONDS = 600
SYSTEM = Actor(type="system")
_FILENAME_SAFE = re.compile(r"[^A-Za-z0-9._ -]")


@dataclass(frozen=True)
class PushEvent:
    """A push to a project's tracked branch, for the builds module to act on."""

    org_id: uuid.UUID
    project_id: uuid.UUID
    commit_sha: str


@dataclass(frozen=True)
class WebhookOutcome:
    status: str
    pushes: list[PushEvent] = field(default_factory=list)


class IntegrationNotConfiguredError(NimboraError):
    status_code = 503
    code = "not-configured"
    title = "Integration not configured"


class SourceError(NimboraError):
    status_code = 422
    code = "invalid-source"
    title = "Source not usable"


def github_app(settings: Settings) -> GitHubApp:
    try:
        return GitHubApp(settings)
    except GitHubNotConfiguredError as exc:
        raise IntegrationNotConfiguredError(str(exc)) from exc


def github_status(settings: Settings) -> GitHubStatusOut:
    if settings.github_enabled:
        return GitHubStatusOut(enabled=True, app_slug=settings.github_app_slug)
    return GitHubStatusOut(
        enabled=False,
        app_slug=None,
        reason=(
            "The instance operator has not configured a GitHub App "
            "(see docs/integrations/github-app.md)."
        ),
    )


def _github_error(exc: GitHubError) -> NimboraError:
    return SourceError(str(exc))


# --- install flow --------------------------------------------------------------------------


def _state_key(state: str) -> str:
    return "gh-state:" + hashlib.sha256(state.encode()).hexdigest()


async def start_install(ctx: OrgContext, *, redis: Redis, settings: Settings) -> str:
    if not ctx.principal.is_session:
        raise ForbiddenError("Connecting GitHub requires a signed-in user.")
    app = github_app(settings)
    state = secrets.token_urlsafe(32)
    value = json.dumps({"org_id": str(ctx.org_id), "user_id": str(ctx.principal.user_id)})
    await redis.set(_state_key(state), value, ex=STATE_TTL_SECONDS)
    return app.install_url(state)


async def complete_install(
    db: AsyncSession,
    *,
    principal: Principal,
    installation_id: int,
    code: str,
    state: str,
    redis: Redis,
    app: GitHubApp,
    meta: RequestMeta,
) -> InstallationLinked:
    raw = await redis.getdel(_state_key(state))
    if raw is None:
        raise UnauthorizedError(
            "This GitHub connection link expired or was already used. Start again."
        )
    data = json.loads(raw)
    if data.get("user_id") != str(principal.user_id):
        raise ForbiddenError("This GitHub connection was started by a different user.")
    org_id = uuid.UUID(data["org_id"])

    # Prove the signed-in user can see this installation on GitHub. Without this check, anyone
    # could claim someone else's installation by editing installation_id in the callback URL.
    # The user OAuth token is used only for this check and never stored.
    try:
        user_token = await app.exchange_code(code)
        allowed = await app.user_can_access_installation(user_token, installation_id)
        info = await app.get_installation(installation_id) if allowed else None
    except GitHubError as exc:
        raise _github_error(exc) from exc
    if info is None:
        raise ForbiddenError("Your GitHub account does not have access to that installation.")

    # The user must still be allowed to manage integrations in that org.
    org_slug = await orgs.org_slug_by_id(db, org_id)
    ctx = await orgs.resolve_context(db, slug=org_slug or "", principal=principal)
    if org_slug is None or ctx is None or not ctx.can(Permission.INTEGRATION_WRITE):
        raise ForbiddenError("You can no longer manage integrations in that organization.")

    existing = (
        await db.execute(
            select(GitHubInstallation).where(GitHubInstallation.installation_id == installation_id)
        )
    ).scalar_one_or_none()
    if existing is not None and existing.org_id != org_id:
        raise ConflictError("This GitHub installation is already linked to another organization.")
    if existing is None:
        existing = GitHubInstallation(
            org_id=org_id,
            installation_id=installation_id,
            account_login=info.account_login,
            account_type=info.account_type,
            linked_by_user_id=principal.user_id,
        )
        db.add(existing)
    else:
        existing.status = "active"
        existing.account_login = info.account_login
    await db.flush()
    await set_tenant(db, org_id)
    audit.record(
        db, meta=meta, actor=principal.actor(), action="integration.github.link", org_id=org_id,
        target_type="github_installation", target_id=existing.id,
        metadata={"installation_id": installation_id, "account": info.account_login},
    )  # fmt: skip
    return InstallationLinked(
        org_slug=org_slug, installation=InstallationOut.model_validate(existing)
    )


async def list_installations(db: AsyncSession, ctx: OrgContext) -> list[InstallationOut]:
    rows = (
        await db.execute(
            select(GitHubInstallation)
            .where(GitHubInstallation.org_id == ctx.org_id)
            .order_by(GitHubInstallation.id)
        )
    ).scalars()
    return [InstallationOut.model_validate(r) for r in rows]


async def _installation(db: AsyncSession, ctx: OrgContext, ref: uuid.UUID) -> GitHubInstallation:
    inst = (
        await db.execute(
            select(GitHubInstallation).where(
                GitHubInstallation.org_id == ctx.org_id, GitHubInstallation.id == ref
            )
        )
    ).scalar_one_or_none()
    if inst is None:
        raise NotFoundError("Installation not found.")
    return inst


async def unlink_installation(
    db: AsyncSession, ctx: OrgContext, *, ref: uuid.UUID, meta: RequestMeta
) -> None:
    inst = await _installation(db, ctx, ref)
    await db.delete(inst)
    audit.record(
        db, meta=meta, actor=ctx.principal.actor(), action="integration.github.unlink",
        org_id=ctx.org_id, target_type="github_installation", target_id=inst.id,
        metadata={"installation_id": inst.installation_id},
    )  # fmt: skip


async def list_repositories(
    db: AsyncSession, ctx: OrgContext, *, ref: uuid.UUID, app: GitHubApp
) -> list[RepositoryOut]:
    inst = await _installation(db, ctx, ref)
    if inst.status != "active":
        raise SourceError(f"This installation is {inst.status} on GitHub.")
    try:
        repos = await app.list_repositories(inst.installation_id)
    except GitHubError as exc:
        raise _github_error(exc) from exc
    return [
        RepositoryOut(
            id=r.id, full_name=r.full_name, default_branch=r.default_branch, private=r.private
        )
        for r in sorted(repos, key=lambda r: r.full_name.lower())
    ]


# --- webhooks ------------------------------------------------------------------------------


def verify_signature(secret: str, body: bytes, header: str | None) -> bool:
    if not header or not header.startswith("sha256="):
        return False
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header)


async def handle_webhook(
    db: AsyncSession,
    *,
    settings: Settings,
    event: str,
    delivery_id: str,
    signature: str | None,
    body: bytes,
    meta: RequestMeta,
) -> WebhookOutcome:
    secret = settings.github_webhook_secret
    if secret is None or not settings.github_enabled:
        raise IntegrationNotConfiguredError("GitHub is not configured on this instance.")
    if not verify_signature(secret.get_secret_value(), body, signature):
        raise UnauthorizedError("Invalid webhook signature.")
    try:
        payload: dict[str, Any] = json.loads(body)
    except ValueError as exc:
        raise SourceError("Webhook body is not JSON.") from exc

    installation_id = (payload.get("installation") or {}).get("id")
    inserted = await db.execute(
        insert(WebhookDelivery)
        .values(
            id=uuid7(),
            provider="github",
            delivery_id=delivery_id[:100],
            event=event[:50],
            action=str(payload.get("action"))[:50] if payload.get("action") else None,
            installation_id=installation_id if isinstance(installation_id, int) else None,
            status="received",
            received_at=utcnow(),
        )
        .on_conflict_do_nothing(index_elements=["delivery_id"])
        .returning(WebhookDelivery.id)
    )
    delivery_row = inserted.scalar_one_or_none()
    if delivery_row is None:
        await db.rollback()
        return WebhookOutcome("duplicate")
    await db.commit()

    status = "ignored"
    pushes: list[PushEvent] = []
    if isinstance(installation_id, int):
        inst = (
            await db.execute(
                select(GitHubInstallation).where(
                    GitHubInstallation.installation_id == installation_id
                )
            )
        ).scalar_one_or_none()
        if inst is not None:
            await set_tenant(db, inst.org_id)
            if event == "installation":
                status = _apply_installation_event(db, inst, payload, meta)
            elif event == "push":
                pushes = await _apply_push(db, inst, payload, meta)
                status = "processed" if pushes else "ignored"
    delivery = await db.get(WebhookDelivery, delivery_row)
    if delivery is not None:
        delivery.status = status
        delivery.processed_at = utcnow()
    await db.commit()
    return WebhookOutcome(status, pushes)


def _apply_installation_event(
    db: AsyncSession, inst: GitHubInstallation, payload: dict[str, Any], meta: RequestMeta
) -> str:
    new_status = {"deleted": "deleted", "suspend": "suspended", "unsuspend": "active"}.get(
        str(payload.get("action"))
    )
    if new_status is None or new_status == inst.status:
        return "ignored"
    inst.status = new_status
    audit.record(
        db, meta=meta, actor=SYSTEM, action=f"integration.github.{new_status}", org_id=inst.org_id,
        target_type="github_installation", target_id=inst.id,
    )  # fmt: skip
    return "processed"


async def _apply_push(
    db: AsyncSession, inst: GitHubInstallation, payload: dict[str, Any], meta: RequestMeta
) -> list[PushEvent]:
    repo_id = (payload.get("repository") or {}).get("id")
    ref = str(payload.get("ref") or "")
    sha = str(payload.get("after") or "")
    if (
        not isinstance(repo_id, int)
        or not ref.startswith("refs/heads/")
        or not re.fullmatch(r"[0-9a-f]{40}", sha)
    ):
        return []
    branch = ref.removeprefix("refs/heads/")
    rows = (
        (
            await db.execute(
                select(ProjectSource).where(
                    ProjectSource.org_id == inst.org_id,
                    ProjectSource.installation_ref == inst.id,
                    ProjectSource.repository_id == repo_id,
                    ProjectSource.branch == branch,
                )
            )
        )
        .scalars()
        .all()
    )
    for source in rows:
        source.last_push_sha = sha
        source.last_push_at = utcnow()
    return [PushEvent(inst.org_id, s.project_id, sha) for s in rows]


# --- project sources -----------------------------------------------------------------------


async def _source_for(
    db: AsyncSession, ctx: OrgContext, project_id: uuid.UUID
) -> ProjectSource | None:
    return (
        await db.execute(
            select(ProjectSource).where(
                ProjectSource.org_id == ctx.org_id, ProjectSource.project_id == project_id
            )
        )
    ).scalar_one_or_none()


async def latest_snapshot(
    db: AsyncSession, org_id: uuid.UUID, project_id: uuid.UUID
) -> SourceSnapshot | None:
    return (
        await db.execute(
            select(SourceSnapshot)
            .where(SourceSnapshot.org_id == org_id, SourceSnapshot.project_id == project_id)
            .order_by(SourceSnapshot.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


async def _source_out(db: AsyncSession, ctx: OrgContext, source: ProjectSource) -> SourceOut:
    snap = await latest_snapshot(db, ctx.org_id, source.project_id)
    if snap is not None and source.kind == "github" and snap.kind != "github":
        snap = None
    return SourceOut(
        kind=source.kind,  # type: ignore[arg-type]
        installation=source.installation_ref,
        repository_id=source.repository_id,
        repository_full_name=source.repository_full_name,
        branch=source.branch,
        root_directory=source.root_directory,
        last_push_sha=source.last_push_sha,
        last_push_at=source.last_push_at,
        latest_snapshot=SnapshotOut.model_validate(snap) if snap else None,
        updated_at=source.updated_at,
    )


async def get_source(db: AsyncSession, ctx: OrgContext, *, project_slug: str) -> SourceOut:
    project = await projects.get_project(db, ctx, project_slug)
    source = await _source_for(db, ctx, project.id)
    if source is None:
        raise NotFoundError("This project has no source yet.")
    return await _source_out(db, ctx, source)


async def set_github_source(
    db: AsyncSession,
    ctx: OrgContext,
    *,
    project_slug: str,
    installation_ref: uuid.UUID,
    repository_id: int,
    branch: str | None,
    root_directory: str,
    app: GitHubApp,
    meta: RequestMeta,
) -> SourceOut:
    project = await projects.get_project(db, ctx, project_slug)
    repos = await list_repositories(db, ctx, ref=installation_ref, app=app)
    repo = next((r for r in repos if r.id == repository_id), None)
    if repo is None:
        raise SourceError("That repository is not available through this GitHub installation.")
    source = await _source_for(db, ctx, project.id)
    if source is None:
        source = ProjectSource(org_id=ctx.org_id, project_id=project.id, kind="github")
        db.add(source)
    source.kind = "github"
    source.installation_ref = installation_ref
    source.repository_id = repo.id
    source.repository_full_name = repo.full_name
    source.branch = branch or repo.default_branch
    source.root_directory = root_directory
    source.last_push_sha = None
    source.last_push_at = None
    await db.flush()
    audit.record(
        db, meta=meta, actor=ctx.principal.actor(), action="source.set", org_id=ctx.org_id,
        target_type="project", target_id=project.id,
        metadata={"kind": "github", "repository": repo.full_name, "branch": source.branch,
                  "root_directory": root_directory},
    )  # fmt: skip
    return await _source_out(db, ctx, source)


async def remove_source(
    db: AsyncSession, ctx: OrgContext, *, project_slug: str, meta: RequestMeta
) -> None:
    project = await projects.get_project(db, ctx, project_slug)
    source = await _source_for(db, ctx, project.id)
    if source is None:
        raise NotFoundError("This project has no source.")
    await db.delete(source)
    audit.record(
        db, meta=meta, actor=ctx.principal.actor(), action="source.remove", org_id=ctx.org_id,
        target_type="project", target_id=project.id,
    )  # fmt: skip


def _safe_filename(name: str | None) -> str | None:
    if not name:
        return None
    base = name.replace("\\", "/").rsplit("/", 1)[-1]
    return _FILENAME_SAFE.sub("_", base)[:255] or None


def _suffix_for(path: Path) -> str:
    with path.open("rb") as f:
        return "zip" if f.read(2) == b"PK" else "tar.gz"


async def _validate_archive(path: Path) -> None:
    def check() -> None:
        with open_archive(path) as tree:
            if not tree.files:
                raise ArchiveError("The archive contains no files.")

    try:
        await anyio.to_thread.run_sync(check)
    except ArchiveError as exc:
        raise SourceError(str(exc)) from exc


async def save_upload(
    db: AsyncSession,
    ctx: OrgContext,
    *,
    project_slug: str,
    filename: str | None,
    chunks: AsyncIterator[bytes],
    root_directory: str,
    store: LocalArtifactStore,
    settings: Settings,
    meta: RequestMeta,
) -> SourceOut:
    project = await projects.get_project(db, ctx, project_slug)
    snapshot_id = uuid7()
    tmp_key = snapshot_key(ctx.org_id, snapshot_id, "upload")
    try:
        stored = await store.write_stream(tmp_key, chunks, max_bytes=settings.upload_max_bytes)
    except ArtifactError as exc:
        raise SourceError(str(exc)) from exc
    path = store.path_for(tmp_key)
    try:
        await _validate_archive(path)
        final_key = snapshot_key(ctx.org_id, snapshot_id, _suffix_for(path))
        await anyio.Path(path).rename(store.path_for(final_key))
    except BaseException:
        await store.delete(tmp_key)
        raise

    snapshot = SourceSnapshot(
        id=snapshot_id,
        org_id=ctx.org_id,
        project_id=project.id,
        kind="upload",
        artifact_key=final_key,
        size_bytes=stored.size_bytes,
        sha256=stored.sha256,
        original_filename=_safe_filename(filename),
        created_by_user_id=ctx.principal.user_id,
    )
    db.add(snapshot)
    source = await _source_for(db, ctx, project.id)
    if source is None:
        source = ProjectSource(org_id=ctx.org_id, project_id=project.id, kind="upload")
        db.add(source)
    source.kind = "upload"
    source.installation_ref = None
    source.repository_id = None
    source.repository_full_name = None
    source.branch = None
    source.root_directory = root_directory
    source.last_push_sha = None
    source.last_push_at = None
    await db.flush()
    audit.record(
        db, meta=meta, actor=ctx.principal.actor(), action="source.upload", org_id=ctx.org_id,
        target_type="source_snapshot", target_id=snapshot.id,
        metadata={"size_bytes": stored.size_bytes, "sha256": stored.sha256},
    )  # fmt: skip
    return await _source_out(db, ctx, source)


# --- used by detection workflows (tenant already set by the caller) ---------------------------


async def source_by_project(
    db: AsyncSession, org_id: uuid.UUID, project_id: uuid.UUID
) -> ProjectSource | None:
    return (
        await db.execute(
            select(ProjectSource).where(
                ProjectSource.org_id == org_id, ProjectSource.project_id == project_id
            )
        )
    ).scalar_one_or_none()


async def snapshot_by_id(
    db: AsyncSession, org_id: uuid.UUID, snapshot_id: uuid.UUID
) -> SourceSnapshot | None:
    return (
        await db.execute(
            select(SourceSnapshot).where(
                SourceSnapshot.org_id == org_id, SourceSnapshot.id == snapshot_id
            )
        )
    ).scalar_one_or_none()


async def create_github_snapshot(
    db: AsyncSession,
    *,
    org_id: uuid.UUID,
    project_id: uuid.UUID,
    ref: str | None,
    app: GitHubApp,
    store: LocalArtifactStore,
    settings: Settings,
    created_by_user_id: uuid.UUID | None,
) -> SourceSnapshot:
    """Download the commit tarball for the project's GitHub source and record a snapshot."""
    source = await source_by_project(db, org_id, project_id)
    if source is None or source.kind != "github" or source.repository_id is None:
        raise SourceError("The project's source is not a GitHub repository.")
    inst = (
        await db.execute(
            select(GitHubInstallation).where(
                GitHubInstallation.org_id == org_id,
                GitHubInstallation.id == source.installation_ref,
            )
        )
    ).scalar_one_or_none()
    if inst is None or inst.status != "active":
        raise SourceError("The GitHub installation for this source is missing or not active.")
    branch = ref or source.branch or "main"
    snapshot_id = uuid7()
    key = snapshot_key(org_id, snapshot_id, "tar.gz")
    try:
        sha = await app.resolve_commit(inst.installation_id, source.repository_id, branch)
        stored = await store.write_stream(
            key,
            app.stream_tarball(inst.installation_id, source.repository_id, sha),
            max_bytes=settings.snapshot_max_bytes,
        )
    except GitHubError as exc:
        raise SourceError(str(exc)) from exc
    except ArtifactError as exc:
        raise SourceError(str(exc)) from exc
    snapshot = SourceSnapshot(
        id=snapshot_id,
        org_id=org_id,
        project_id=project_id,
        kind="github",
        ref=branch,
        commit_sha=sha,
        artifact_key=key,
        size_bytes=stored.size_bytes,
        sha256=stored.sha256,
        created_by_user_id=created_by_user_id,
    )
    db.add(snapshot)
    await db.flush()
    return snapshot
