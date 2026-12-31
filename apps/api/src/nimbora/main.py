"""Application factory. Run with ``uvicorn nimbora.main:create_app --factory``."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from starlette.middleware.cors import CORSMiddleware

from nimbora import __version__
from nimbora.api import v1
from nimbora.core.config import Settings, get_settings
from nimbora.core.errors import register_exception_handlers
from nimbora.core.logging import configure_logging, get_logger
from nimbora.core.middleware import (
    BodySizeLimitMiddleware,
    RequestContextMiddleware,
    SecurityHeadersMiddleware,
    TrustedHostMiddleware,
)
from nimbora.core.runtime import Runtime
from nimbora.modules.deployments import service as deployments
from nimbora.modules.domains import service as domains
from nimbora.modules.infra import service as infra

OPENAPI_URL = f"{v1.API_V1_PREFIX}/openapi.json"
DOCS_URL = f"{v1.API_V1_PREFIX}/docs"
REDOC_URL = f"{v1.API_V1_PREFIX}/redoc"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings)
    log = get_logger("nimbora.app")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        runtime = Runtime.create(settings)
        app.state.runtime = runtime
        # domains and infra first: they may refuse a deletion before deployments tear anything down.
        domains.configure_events()
        infra.configure_events()
        deployments.configure_events(settings, runtime.temporal)
        log.info("startup", version=__version__, environment=settings.environment)
        try:
            yield
        finally:
            await runtime.close()
            log.info("shutdown")

    docs_enabled = settings.openapi_enabled
    app = FastAPI(
        title="Nimbora API",
        version=__version__,
        debug=settings.debug,
        lifespan=lifespan,
        openapi_url=OPENAPI_URL if docs_enabled else None,
        docs_url=DOCS_URL if docs_enabled else None,
        redoc_url=REDOC_URL if docs_enabled else None,
    )

    register_exception_handlers(app)
    app.include_router(v1.probes_router)
    app.include_router(v1.router)

    # Starlette wraps in reverse order: the last middleware added is the outermost.
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
            allow_headers=["authorization", "content-type", "x-request-id", "x-csrf-token"],
            expose_headers=["x-request-id"],
            max_age=600,
        )
    app.add_middleware(
        BodySizeLimitMiddleware,
        max_bytes=settings.max_request_body_bytes,
        overrides=[
            (rf"^{v1.API_V1_PREFIX}/integrations/github/webhook$", settings.webhook_max_bytes),
            (
                rf"^{v1.API_V1_PREFIX}/orgs/[^/]+/projects/[^/]+/source/upload$",
                settings.upload_max_bytes,
            ),
        ],
    )
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.trusted_hosts)
    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(
        SecurityHeadersMiddleware,
        hsts=settings.is_production,
        csp_exempt_paths=(DOCS_URL, REDOC_URL) if docs_enabled else (),
    )
    return app
