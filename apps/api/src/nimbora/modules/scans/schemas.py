from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel

Severity = Literal["critical", "high", "medium", "low", "unknown"]


class Finding(BaseModel):
    id: str
    package: str
    installed: str
    fixed: str | None
    severity: Severity
    title: str | None
    url: str | None
    target: str


class ScanSummary(BaseModel):
    id: uuid.UUID
    build_id: uuid.UUID
    image_digest: str
    trigger: str
    status: Literal["queued", "running", "succeeded", "failed"]
    critical: int
    high: int
    medium: int
    low: int
    unknown: int
    error: str | None
    created_at: datetime
    finished_at: datetime | None


class ScanOut(ScanSummary):
    findings: list[Finding]  # at most 500, most severe first
    findings_total: int
    scanner_version: str | None
    db_updated_at: datetime | None


class ScansOut(BaseModel):
    enabled: bool  # scanning configured on this instance (TRIVY_PATH)
    scans: list[ScanSummary]  # latest per build, newest builds first
