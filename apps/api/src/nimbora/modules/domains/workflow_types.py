"""Domain workflow payloads (standard library only)."""

from __future__ import annotations

from dataclasses import dataclass

ACT_REQUEST = "domains.request_certificate"
ACT_CHECK = "domains.check_certificate"
ACT_DELETE = "domains.delete_certificate"
ACT_PLAN_STATE = "domains.plan_state"
ACT_AFTER_ATTACH = "domains.after_attach"
USER_FACING_ERROR = "UserFacingError"
FINAL_PLAN = ("applied", "failed", "rejected", "discarded", "expired", "no_changes", "gone")
FINAL_CERTIFICATE = ("issued", "failed", "retiring", "deleted")


@dataclass(frozen=True)
class CertificateRef:
    certificate_id: str
    org_id: str
    poll_seconds: int
    started_at: float = 0.0  # workflow time when the first run started (kept across restarts)


@dataclass(frozen=True)
class AttachRef:
    """A domain plan: once applied, certificates it no longer uses are deleted."""

    plan_id: str
    org_id: str
    environment_id: str
    poll_seconds: int


@dataclass(frozen=True)
class AttachOutcome:
    state: str
    retire: list[str]  # certificate IDs to delete
