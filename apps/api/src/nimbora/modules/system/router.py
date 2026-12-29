from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Response, status

from nimbora import __version__
from nimbora.core.runtime import Runtime, get_runtime
from nimbora.modules.system.schemas import LivenessResponse, ReadinessResponse, SystemInfo
from nimbora.modules.system.service import ReadinessService

# Probes live at the root so orchestrators can use conventional paths.
probes_router = APIRouter(tags=["system"])
# Versioned system endpoints, mounted under /api/v1.
router = APIRouter(prefix="/system", tags=["system"])


def get_readiness_service(
    runtime: Annotated[Runtime, Depends(get_runtime)],
) -> ReadinessService:
    return ReadinessService.from_runtime(runtime)


@probes_router.get("/healthz", response_model=LivenessResponse, summary="Liveness probe")
async def healthz() -> LivenessResponse:
    return LivenessResponse()


@probes_router.get(
    "/readyz",
    response_model=ReadinessResponse,
    summary="Readiness probe",
    responses={503: {"model": ReadinessResponse, "description": "A dependency is unavailable"}},
)
async def readyz(
    response: Response,
    service: Annotated[ReadinessService, Depends(get_readiness_service)],
) -> ReadinessResponse:
    result = await service.check()
    if result.status != "ok":
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return result


@router.get("/info", response_model=SystemInfo, summary="Build information")
async def info() -> SystemInfo:
    return SystemInfo(version=__version__)
