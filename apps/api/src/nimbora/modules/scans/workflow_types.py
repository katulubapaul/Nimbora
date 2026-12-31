"""Scan workflow payloads (standard library only)."""

from __future__ import annotations

from nimbora.modules.builds.workflow_types import SCAN_WORKFLOW, ScanRequest

ACT_SCAN = "scans.scan_image"
ACT_LIVE = "deployments.live_builds"  # in deployments: it knows which releases are live
USER_FACING_ERROR = "UserFacingError"

__all__ = ["ACT_LIVE", "ACT_SCAN", "SCAN_WORKFLOW", "USER_FACING_ERROR", "ScanRequest"]
