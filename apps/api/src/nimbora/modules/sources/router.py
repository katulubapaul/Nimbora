from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Request, Response, UploadFile, status

from nimbora.core.deps import DbSession, Meta
from nimbora.core.errors import NimboraError
from nimbora.core.runtime import Runtime, get_runtime
from nimbora.modules.identity.deps import SessionPrincipal
from nimbora.modules.orgs.deps import IntegrationRead, IntegrationWrite, ProjectRead, ProjectWrite
from nimbora.modules.sources import service
from nimbora.modules.sources.schemas import (
    GitHubSourceIn,
    GitHubStatusOut,
    InstallationLinked,
    InstallationOut,
    InstallCallbackIn,
    InstallStartOut,
    RepositoryOut,
    RootDirectory,
    SourceOut,
    WebhookResult,
)

router = APIRouter(tags=["integrations"])
RuntimeDep = Annotated[Runtime, Depends(get_runtime)]
ORG = "/orgs/{org_slug}"
SOURCE = ORG + "/projects/{project_slug}/source"
_UPLOAD_CHUNK = 1024 * 1024


class MissingHeaderError(NimboraError):
    status_code = 400
    code = "bad-request"
    title = "Missing webhook headers"


@router.get(f"{ORG}/integrations/github", response_model=GitHubStatusOut)
async def github_status(ctx: IntegrationRead, runtime: RuntimeDep) -> GitHubStatusOut:
    return service.github_status(runtime.settings)


@router.post(f"{ORG}/integrations/github/install", response_model=InstallStartOut)
async def start_install(ctx: IntegrationWrite, runtime: RuntimeDep) -> InstallStartOut:
    url = await service.start_install(ctx, redis=runtime.redis, settings=runtime.settings)
    return InstallStartOut(install_url=url)


@router.post("/integrations/github/callback", response_model=InstallationLinked)
async def complete_install(
    body: InstallCallbackIn,
    principal: SessionPrincipal,
    db: DbSession,
    meta: Meta,
    runtime: RuntimeDep,
) -> InstallationLinked:
    linked = await service.complete_install(
        db,
        principal=principal,
        installation_id=body.installation_id,
        code=body.code,
        state=body.state,
        redis=runtime.redis,
        app=service.github_app(runtime.settings),
        meta=meta,
    )
    await db.commit()
    return linked


@router.get(f"{ORG}/integrations/github/installations", response_model=list[InstallationOut])
async def list_installations(ctx: IntegrationRead, db: DbSession) -> list[InstallationOut]:
    return await service.list_installations(db, ctx)


@router.delete(
    f"{ORG}/integrations/github/installations/{{installation}}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Unlink an installation from this organization (it stays installed on GitHub)",
)
async def unlink_installation(
    installation: uuid.UUID, ctx: IntegrationWrite, db: DbSession, meta: Meta
) -> Response:
    await service.unlink_installation(db, ctx, ref=installation, meta=meta)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    f"{ORG}/integrations/github/installations/{{installation}}/repositories",
    response_model=list[RepositoryOut],
)
async def list_repositories(
    installation: uuid.UUID, ctx: IntegrationRead, db: DbSession, runtime: RuntimeDep
) -> list[RepositoryOut]:
    return await service.list_repositories(
        db, ctx, ref=installation, app=service.github_app(runtime.settings)
    )


@router.post(
    "/integrations/github/webhook",
    response_model=WebhookResult,
    summary="GitHub webhook receiver (HMAC-verified, no session)",
)
async def github_webhook(
    request: Request, db: DbSession, meta: Meta, runtime: RuntimeDep
) -> WebhookResult:
    event = request.headers.get("x-github-event")
    delivery = request.headers.get("x-github-delivery")
    if not event or not delivery:
        raise MissingHeaderError("X-GitHub-Event and X-GitHub-Delivery are required.")
    body = await request.body()
    result = await service.handle_webhook(
        db,
        settings=runtime.settings,
        event=event,
        delivery_id=delivery,
        signature=request.headers.get("x-hub-signature-256"),
        body=body,
        meta=meta,
    )
    return WebhookResult(status=result)  # type: ignore[arg-type]


# --- project sources -------------------------------------------------------------------------


@router.get(SOURCE, response_model=SourceOut, tags=["sources"])
async def get_source(project_slug: str, ctx: ProjectRead, db: DbSession) -> SourceOut:
    return await service.get_source(db, ctx, project_slug=project_slug)


@router.put(f"{SOURCE}/github", response_model=SourceOut, tags=["sources"])
async def set_github_source(
    project_slug: str,
    body: GitHubSourceIn,
    ctx: ProjectWrite,
    db: DbSession,
    meta: Meta,
    runtime: RuntimeDep,
) -> SourceOut:
    source = await service.set_github_source(
        db,
        ctx,
        project_slug=project_slug,
        installation_ref=body.installation,
        repository_id=body.repository_id,
        branch=body.branch,
        root_directory=body.root_directory,
        app=service.github_app(runtime.settings),
        meta=meta,
    )
    await db.commit()
    return source


@router.post(
    f"{SOURCE}/upload",
    response_model=SourceOut,
    status_code=status.HTTP_201_CREATED,
    tags=["sources"],
    summary="Upload a .tar.gz or .zip archive as the project's source",
)
async def upload_source(
    project_slug: str,
    ctx: ProjectWrite,
    db: DbSession,
    meta: Meta,
    runtime: RuntimeDep,
    file: Annotated[UploadFile, File()],
    root_directory: Annotated[RootDirectory, Form()] = "",
) -> SourceOut:
    async def chunks() -> AsyncIterator[bytes]:
        while chunk := await file.read(_UPLOAD_CHUNK):
            yield chunk

    source = await service.save_upload(
        db,
        ctx,
        project_slug=project_slug,
        filename=file.filename,
        chunks=chunks(),
        root_directory=root_directory,
        store=runtime.artifacts,
        settings=runtime.settings,
        meta=meta,
    )
    await db.commit()
    return source


@router.delete(SOURCE, status_code=status.HTTP_204_NO_CONTENT, tags=["sources"])
async def remove_source(
    project_slug: str, ctx: ProjectWrite, db: DbSession, meta: Meta
) -> Response:
    await service.remove_source(db, ctx, project_slug=project_slug, meta=meta)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
