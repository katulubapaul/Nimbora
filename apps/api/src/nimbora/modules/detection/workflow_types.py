"""Workflow and activity payloads. Standard library only, so the Temporal workflow sandbox can
import this module without pulling in the database or HTTP layers."""

from __future__ import annotations

from dataclasses import dataclass

ACTIVITY_PREPARE = "detection.prepare_snapshot"
ACTIVITY_ANALYZE = "detection.analyze"
ACTIVITY_FAIL = "detection.mark_failed"
USER_FACING_ERROR = "UserFacingError"


@dataclass(frozen=True)
class DetectionInput:
    detection_id: str
    org_id: str


@dataclass(frozen=True)
class DetectionFailure:
    detection_id: str
    org_id: str
    message: str
