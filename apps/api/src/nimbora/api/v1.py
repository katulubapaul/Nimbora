from __future__ import annotations

from fastapi import APIRouter

from nimbora.modules.system import router as system

API_V1_PREFIX = "/api/v1"

router = APIRouter(prefix=API_V1_PREFIX)
router.include_router(system.router)

probes_router = system.probes_router
