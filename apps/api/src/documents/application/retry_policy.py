"""Shared eligibility for showing and executing a normal document retry."""

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from src.core.json_types import JsonDict
from src.documents.application.dtos import (
    DocumentLifecycleStatus,
    FailureCode,
    document_is_retryable,
    document_lifecycle_status,
)
from src.documents.domain.models import DocumentStatus, DocumentType
from src.documents.domain.upload_policy import WBS_ANALYSIS_EXCLUDED_DETAIL, is_analysis_excluded

OPERATION_SENSITIVE_STATUSES = frozenset(
    {
        DocumentStatus.PARSING,
        DocumentStatus.PARSED_PENDING_ANALYSIS,
        DocumentStatus.UPLOADED,
    }
)
RETRY_CANDIDATE_STATUSES = OPERATION_SENSITIVE_STATUSES | {
    DocumentStatus.ERROR,
    DocumentStatus.NEEDS_CHANGES,
}


@dataclass(frozen=True)
class RetryContext:
    prior_usage: bool = False
    phase: str | None = None
    lease_valid: bool = False
    outcome: str | None = None
    failed_at: datetime | None = None
    unavailable: bool = False
    # Live consent for this project's document-AI egress. Last on purpose: this dataclass is built
    # positionally elsewhere, so a new field in the middle would silently shift every value.
    # None means "not evaluated": the stored blocker is then the only evidence and the retry stays
    # denied.
    ai_consent_granted: bool | None = None


# A budget only produces comparable rows from Excel. A PDF or Word budget is accepted at upload
# (upload_policy) but parses as free text, so its analysis can never complete: retrying the same
# file is a guaranteed failure, not a transient one.
UNSTRUCTURED_BUDGET_FORMATS = frozenset({".pdf", ".docx"})

_BLOCKER_ALIASES = {"DOCUMENT_AI_EGRESS_BLOCKED": FailureCode.AI_AUTHORIZATION_REQUIRED}


class RetryDocument(Protocol):
    @property
    def upload_status(self) -> DocumentStatus: ...

    @property
    def document_type(self) -> DocumentType | None: ...

    @property
    def document_metadata(self) -> JsonDict: ...


@dataclass(frozen=True)
class RetryDenial:
    code: FailureCode
    detail: str


def retry_lifecycle(
    document: RetryDocument, *, has_pending_review: bool
) -> DocumentLifecycleStatus:
    return document_lifecycle_status(
        document.upload_status,
        has_pending_review=has_pending_review,
        analysis_attempt_failed=(document.document_metadata or {}).get(
            "analysis_last_attempt_incomplete"
        )
        is True,
    )


def structured_budget_format(document: RetryDocument) -> str | None:
    """The unsupported file format of a budget document, or None when it is not one."""
    if document.document_type is not DocumentType.BUDGET:
        return None
    name = str(getattr(document, "filename", "") or "").lower()
    dot = name.rfind(".")
    suffix = name[dot:] if dot >= 0 else ""
    return suffix if suffix in UNSTRUCTURED_BUDGET_FORMATS else None


def retry_policy_blocker(
    document: RetryDocument,
    *,
    blocker_code: object = None,
    consent_granted: bool | None = None,
) -> RetryDenial | None:
    """State-independent exclusions; check before acquiring retry locks."""
    if is_analysis_excluded(document.document_type):
        return RetryDenial(FailureCode.RETRY_UNAVAILABLE, WBS_ANALYSIS_EXCLUDED_DETAIL)
    if structured_budget_format(document) is not None:
        return RetryDenial(
            FailureCode.STRUCTURED_SOURCE_FORMAT,
            "A PDF/Word budget cannot produce structured rows; upload the Excel version.",
        )
    metadata = document.document_metadata or {}
    if blocker_code is None:
        blocker_code = metadata.get("analysis_blocker_code")
    # The persisted blocker code names the transport gate; the buyer-facing failure is the missing
    # project AI authorization it implies.
    blocker_code = _BLOCKER_ALIASES.get(str(blocker_code), blocker_code)
    for code in (
        FailureCode.AI_AUTHORIZATION_REQUIRED,
        FailureCode.N4_PARTIAL_RESULTS,
        FailureCode.N4_PRIOR_RUN_RECONCILIATION_REQUIRED,
        FailureCode.N4_BUDGET_NOT_CONFIGURED,
        FailureCode.N4_BUDGET_EXCEEDED,
    ):
        if code != blocker_code:
            continue
        if code is FailureCode.AI_AUTHORIZATION_REQUIRED and consent_granted is True:
            # The marker is stale: consent exists now, so this attempt may run. The new result
            # replaces the marker; if it blocks again, the blocker comes back on its own.
            continue
        return RetryDenial(code, "Resolve the analysis blocker before retrying this document.")
    if isinstance(metadata.get("n4_only_pilot"), dict):
        return RetryDenial(
            FailureCode.MANUAL_REVIEW_REQUIRED,
            "N4-only pilot is restricted to its approved operation",
        )
    recovery = metadata.get("processing_recovery")
    if isinstance(recovery, dict) and recovery.get("outcome") == "fail_retryable":
        if recovery.get("reason") == "n4_only_manual_review_required":
            return RetryDenial(
                FailureCode.MANUAL_REVIEW_REQUIRED, "Manual review is required before retrying."
            )
        if recovery.get("reason") == "configuration_required":
            return RetryDenial(
                FailureCode.SETUP_REQUIRED,
                "Processing configuration must be resolved before retrying.",
            )
    return None


def retry_denial(
    document: RetryDocument,
    lifecycle: DocumentLifecycleStatus,
    context: RetryContext,
    *,
    blocker_code: object = None,
) -> RetryDenial | None:
    """Decide from persisted inputs. A write must still recheck current state under lock."""
    blocker = retry_policy_blocker(
        document, blocker_code=blocker_code, consent_granted=context.ai_consent_granted
    )
    if blocker:
        return blocker
    if context.unavailable:
        return RetryDenial(FailureCode.RETRY_UNAVAILABLE, "Current retry state is unavailable.")
    if context.prior_usage:
        return RetryDenial(
            FailureCode.N4_PRIOR_RUN_RECONCILIATION_REQUIRED,
            "Earlier N4 usage exists for this revision; reconcile before reprocessing.",
        )
    retryable = document_is_retryable(lifecycle)
    if lifecycle != DocumentLifecycleStatus.REVIEW_REQUIRED:
        if context.phase in {"RUNNING", "CLAIMED"}:
            retryable = not context.lease_valid and (
                retryable or document.upload_status in OPERATION_SENSITIVE_STATUSES
            )
        elif document.upload_status == DocumentStatus.UPLOADED:
            retryable = context.phase is None or (
                context.phase == "PENDING" and context.outcome == "dispatch_unconfirmed"
            )
        elif (
            document.upload_status in OPERATION_SENSITIVE_STATUSES and context.phase == "COMPLETED"
        ):
            retryable = False
    if retryable:
        return None
    return RetryDenial(
        FailureCode.RETRY_UNAVAILABLE,
        f"Document cannot be retried while lifecycle state is '{lifecycle.value}'.",
    )
