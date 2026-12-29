"""Imports every ORM model so ``Base.metadata`` is complete (used by Alembic and tests)."""

from nimbora.core.db import Base
from nimbora.modules.audit import models as audit_models
from nimbora.modules.identity import models as identity_models
from nimbora.modules.orgs import models as orgs_models
from nimbora.modules.projects import models as projects_models

__all__ = ["Base", "audit_models", "identity_models", "orgs_models", "projects_models"]
