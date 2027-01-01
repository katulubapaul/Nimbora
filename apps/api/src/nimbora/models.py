"""Imports every ORM model so ``Base.metadata`` is complete (used by Alembic and tests)."""

from nimbora.core.db import Base
from nimbora.modules.alerts import models as alerts_models
from nimbora.modules.assistant import models as assistant_models
from nimbora.modules.audit import models as audit_models
from nimbora.modules.builds import models as builds_models
from nimbora.modules.costs import models as costs_models
from nimbora.modules.deployments import models as deployments_models
from nimbora.modules.detection import models as detection_models
from nimbora.modules.domains import models as domains_models
from nimbora.modules.identity import models as identity_models
from nimbora.modules.infra import models as infra_models
from nimbora.modules.orgs import models as orgs_models
from nimbora.modules.projects import models as projects_models
from nimbora.modules.providers import models as providers_models
from nimbora.modules.scans import models as scans_models
from nimbora.modules.sources import models as sources_models
from nimbora.modules.variables import models as variables_models

__all__ = [
    "Base",
    "alerts_models",
    "assistant_models",
    "audit_models",
    "builds_models",
    "costs_models",
    "deployments_models",
    "detection_models",
    "domains_models",
    "identity_models",
    "infra_models",
    "orgs_models",
    "projects_models",
    "providers_models",
    "scans_models",
    "sources_models",
    "variables_models",
]
