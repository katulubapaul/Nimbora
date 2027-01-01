"""Build workflow payloads (standard library only; imported inside the workflow sandbox)."""

from __future__ import annotations

from dataclasses import dataclass

ACTIVITY_PREPARE = "builds.prepare"
ACTIVITY_RUN = "builds.run"
ACTIVITY_FAIL = "builds.mark_failed"
ACTIVITY_CANCELED = "builds.mark_canceled"
USER_FACING_ERROR = "UserFacingError"
WORKFLOW_NAME = "BuildImage"


@dataclass(frozen=True)
class BuildInput:
    build_id: str
    org_id: str
    timeout_seconds: int


@dataclass(frozen=True)
class BuildFailure:
    build_id: str
    org_id: str
    message: str


SCAN_WORKFLOW = "ScanImage"  # Phase 5e: started after a successful build (module scans)


@dataclass(frozen=True)
class ScanRequest:
    build_id: str
    org_id: str
    trigger: str = "build"  # build, manual, schedule
    scan_id: str = ""  # set when the API already created the scan row
