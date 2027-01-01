from __future__ import annotations

from fastapi import APIRouter

from nimbora.api import github_signin, onboarding, webhooks
from nimbora.modules.alerts import router as alerts
from nimbora.modules.assistant import router as assistant
from nimbora.modules.builds import router as builds
from nimbora.modules.costs import router as costs
from nimbora.modules.deployments import router as deployments
from nimbora.modules.detection import router as detection
from nimbora.modules.domains import router as domains
from nimbora.modules.identity import router as identity
from nimbora.modules.infra import router as infra
from nimbora.modules.observe import router as observe
from nimbora.modules.orgs import router as orgs
from nimbora.modules.projects import router as projects
from nimbora.modules.providers import router as providers
from nimbora.modules.scans import router as scans
from nimbora.modules.sources import router as sources
from nimbora.modules.system import router as system
from nimbora.modules.variables import router as variables

API_V1_PREFIX = "/api/v1"

router = APIRouter(prefix=API_V1_PREFIX)
router.include_router(system.router)
router.include_router(onboarding.router)
router.include_router(github_signin.router)
router.include_router(identity.router)
router.include_router(orgs.router)
router.include_router(projects.router)
router.include_router(sources.router)
router.include_router(detection.router)
router.include_router(builds.router)
router.include_router(deployments.router)
router.include_router(providers.router)
router.include_router(infra.router)
router.include_router(variables.router)
router.include_router(domains.router)
router.include_router(observe.router)
router.include_router(alerts.router)
router.include_router(scans.router)
router.include_router(costs.router)
router.include_router(assistant.router)
router.include_router(webhooks.router)

probes_router = system.probes_router
