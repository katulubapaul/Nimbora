"""Domain workflows. Deterministic: all I/O happens in activities."""

from __future__ import annotations

import contextlib
from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import WorkflowAlreadyStartedError
from temporalio.workflow import ParentClosePolicy

with workflow.unsafe.imports_passed_through():
    from nimbora.modules.domains.workflow_types import (
        ACT_AFTER_ATTACH,
        ACT_CHECK,
        ACT_DELETE,
        ACT_PLAN_STATE,
        ACT_REQUEST,
        FINAL_CERTIFICATE,
        FINAL_PLAN,
        AttachOutcome,
        AttachRef,
        CertificateRef,
    )

_RETRY = RetryPolicy(
    initial_interval=timedelta(seconds=5),
    maximum_interval=timedelta(minutes=5),
    maximum_attempts=20,
    non_retryable_error_types=["UserFacingError"],
)
_SHORT = timedelta(minutes=2)
VALIDATION_WINDOW = timedelta(hours=73)  # ACM itself gives up after 72 hours
RETIRE_WINDOW = timedelta(hours=24)  # CloudFront can hold a certificate for a while
PLAN_WINDOW = timedelta(hours=26)  # plans expire after 24 hours
_RESTART_EVERY = 200  # keep event histories short (continue-as-new)


def _now(ref: CertificateRef) -> float:
    return ref.started_at or workflow.now().timestamp()


@workflow.defn(name="RequestCertificate")
class RequestCertificateWorkflow:
    """Request the certificate, then poll ACM until it is issued, fails, or is superseded."""

    @workflow.run  # noqa: RET503 - ends with continue-as-new
    async def run(self, ref: CertificateRef) -> str:
        started = _now(ref)
        status: str
        if not ref.started_at:
            status = await workflow.execute_activity(
                ACT_REQUEST, ref, result_type=str, start_to_close_timeout=_SHORT,
                retry_policy=_RETRY,
            )  # fmt: skip
        else:
            status = "pending_validation"
        for _ in range(_RESTART_EVERY):
            if status in FINAL_CERTIFICATE:
                return status
            if workflow.now().timestamp() - started > VALIDATION_WINDOW.total_seconds():
                return "pending_validation"  # ACM reports the timeout; nothing more to wait for
            await workflow.sleep(timedelta(seconds=ref.poll_seconds))
            status = await workflow.execute_activity(
                ACT_CHECK, ref, result_type=str, start_to_close_timeout=_SHORT,
                retry_policy=_RETRY,
            )  # fmt: skip
        workflow.continue_as_new(
            CertificateRef(ref.certificate_id, ref.org_id, ref.poll_seconds, started)
        )


@workflow.defn(name="RetireCertificate")
class RetireCertificateWorkflow:
    """Delete a certificate from ACM once nothing uses it any more."""

    @workflow.run  # noqa: RET503 - ends with continue-as-new
    async def run(self, ref: CertificateRef) -> bool:
        started = _now(ref)
        delay = max(ref.poll_seconds, 1)
        for _ in range(_RESTART_EVERY):
            gone: bool = await workflow.execute_activity(
                ACT_DELETE, ref, result_type=bool, start_to_close_timeout=_SHORT,
                retry_policy=_RETRY,
            )  # fmt: skip
            if gone:
                return True
            if workflow.now().timestamp() - started > RETIRE_WINDOW.total_seconds():
                return False
            await workflow.sleep(timedelta(seconds=delay))
            delay = min(delay * 2, 600)
        workflow.continue_as_new(
            CertificateRef(ref.certificate_id, ref.org_id, ref.poll_seconds, started)
        )


@workflow.defn(name="AttachDomains")
class AttachDomainsWorkflow:
    """Wait for a domain plan to finish; once applied, delete certificates it replaced."""

    @workflow.run
    async def run(self, ref: AttachRef) -> str:
        state = ""
        started = workflow.now().timestamp()
        delay = max(ref.poll_seconds, 1)
        # Plans expire after 24 hours, so this ends; the delay grows to keep the history short.
        while workflow.now().timestamp() - started < PLAN_WINDOW.total_seconds():
            state = await workflow.execute_activity(
                ACT_PLAN_STATE, ref, result_type=str, start_to_close_timeout=_SHORT,
                retry_policy=_RETRY,
            )  # fmt: skip
            if state in FINAL_PLAN:
                break
            await workflow.sleep(timedelta(seconds=delay))
            delay = min(delay * 2, 300)
        if state not in ("applied", "no_changes"):
            return state
        outcome: AttachOutcome = await workflow.execute_activity(
            ACT_AFTER_ATTACH, ref, result_type=AttachOutcome, start_to_close_timeout=_SHORT,
            retry_policy=_RETRY,
        )  # fmt: skip
        for cert_id in outcome.retire:
            with contextlib.suppress(WorkflowAlreadyStartedError):  # already being deleted
                await workflow.start_child_workflow(
                    "RetireCertificate",
                    CertificateRef(cert_id, ref.org_id, ref.poll_seconds),
                    id=f"certificate-retire-{cert_id}",
                    parent_close_policy=ParentClosePolicy.ABANDON,
                )
        return state
