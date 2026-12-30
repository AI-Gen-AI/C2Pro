"""
Alert Application DTOs.

Request and Response Data Transfer Objects.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator, model_validator

from src.analysis.domain.selective_review import GlobalCoverageStatus, SelectiveCoverageRow


class AlertRuleConfigPayload(BaseModel):
    id: str
    name: str
    description: str
    enabled: bool
    threshold: int
    severity: str


class AlertSubscriptionConfigPayload(BaseModel):
    emailEnabled: bool = False
    emailAddress: str = ""
    slackEnabled: bool = False
    slackChannel: str = ""

    @field_validator("emailAddress", "slackChannel", mode="before")
    @classmethod
    def _strip_delivery_target(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value

    @model_validator(mode="after")
    def validate_delivery_targets(self) -> AlertSubscriptionConfigPayload:
        if self.emailEnabled:
            local_part, separator, domain_part = self.emailAddress.partition("@")
            if not separator or not local_part or "." not in domain_part:
                raise ValueError(
                    "emailAddress must be a valid email when email notifications are enabled"
                )

        if self.slackEnabled and (
            not self.slackChannel.startswith("#") or len(self.slackChannel) < 2
        ):
            raise ValueError("slackChannel must start with # when Slack notifications are enabled")

        return self


class AlertWorkspaceSettingsPayload(BaseModel):
    rules: list[AlertRuleConfigPayload] = Field(default_factory=list)
    subscriptions: AlertSubscriptionConfigPayload | None = None


class CreateAlertRequest(BaseModel):
    project_id: UUID
    rule_code: str
    category: Literal["SCOPE", "BUDGET", "QUALITY", "TECHNICAL", "LEGAL", "TIME"]
    severity: Literal["low", "medium", "high", "critical"]
    message: str
    affected_entities: dict[str, Any] = Field(default_factory=dict)


class ReviewAlertRequest(BaseModel):
    decision: Literal["approve", "reject"]
    comment: str = ""


class BulkReviewRequest(BaseModel):
    alert_ids: list[str]
    decision: Literal["approve", "reject"]
    comment: str = ""


class BulkDeleteRequest(BaseModel):
    alert_ids: list[str]
    status_filter: str | None = None


class AttachEvidenceRequest(BaseModel):
    type: Literal["note", "screenshot", "document_excerpt"]
    content: str
    source: str = "manual_review"


class ResolveAlertRequest(BaseModel):
    """SECURITY (EPIC-OPS-DOCFLOW Stream C): resolver identity is never
    accepted from the client — it is always the authenticated session's
    user_id. A client-supplied resolved_by here would let any authenticated
    user forge a resolution as another user, corrupting the audit trail."""

    resolution: str
    root_cause: str | None = None


class BulkResolveRequest(BaseModel):
    alert_ids: list[str]
    resolution: str
    root_cause: str | None = None


class StructuredSourceReference(BaseModel):
    """S4: ONE original Budget row / Schedule activity a finding rests on (revision-bound, hash-carrying)."""

    family: str
    document_id: str
    revision_id: str
    source_locator: str
    blob_sha256: str | None = None


class DetectionEvidenceResponse(BaseModel):
    """Detector-produced provenance; distinct from reviewer-attached evidence."""

    source_clause_id: str | None = None
    source_document_id: str | None = None
    source_revision_id: str | None = None
    source_locator: str | None = None
    claim: str = ""
    quote: str = ""
    structured_sources: list[StructuredSourceReference] = Field(default_factory=list)
    contract_source: dict[str, str] | None = None


class FindingSourceResponse(BaseModel):
    """Review evidence of a finding-derived (N4 risk) alert; every field is optional and never invented."""

    # Document whose review holds the finding; only from verified provenance.
    review_document_id: str | None = None
    clause_ref: str | None = None
    # Literal source text, only when the finding's quote was verified.
    quote: str | None = None
    # Original-document page, only when the page map located the quote.
    page_number: int | None = None


class AlertResponse(BaseModel):
    id: UUID
    project_id: UUID
    tenant_id: UUID
    rule_code: str
    category: str
    severity: str
    # Additive. ASSESSED: ``severity`` is a rule/extractor/human value.
    # PROPOSED_UNVALIDATED / UNASSESSED (finding-derived alerts only): ``severity``
    # is a storage placeholder and must not be presented as an assessment.
    severity_status: Literal["ASSESSED", "PROPOSED_UNVALIDATED", "UNASSESSED"] = "ASSESSED"
    severity_proposed: Literal["critical", "high", "medium", "low"] | None = None
    # ADR-034 F1 contract, absent on legacy alerts.
    approval_status: Literal["PENDING", "APPROVED", "REJECTED"] | None = Field(default=None, exclude_if=lambda v: v is None)
    # ADR-034 Enmienda 1: provenance of an accepted finding; absent on legacy alerts.
    acceptance_source: Literal["AUTO_C2PRO", "HUMAN"] | None = Field(default=None, exclude_if=lambda v: v is None)
    alert_metadata: dict[str, Any] | None = Field(default=None, exclude_if=lambda v: v is None)
    finding_source: FindingSourceResponse | None = None
    message: str
    status: str
    affected_entities: dict[str, Any] = Field(default_factory=dict)
    source_clause_id: UUID | None = None
    detection_evidence: DetectionEvidenceResponse | None = None
    # Additive: "VERIFIED" | "NOT_VERIFIED" for detector-origin risk alerts; None when unknown.
    evidence_status: Literal["VERIFIED", "NOT_VERIFIED"] | None = None
    economic_discrepancy_key: str | None = None
    # Additive: typed values of a cross-document finding (amounts, dates, days, item); None when not recorded.
    coherence_facts: dict[str, Any] | None = None
    economic_impact_accounting: str | None = None
    related_rule_codes: list[str] = Field(default_factory=list)
    severity_qualification: str | None = None
    original_row_binding: str | None = None
    reviewed_by: UUID | None = None
    reviewed_at: datetime | None = None
    root_cause: str | None = None
    sla_policy_name: str | None = None
    sla_due_at: datetime | None = None
    created_at: datetime

    class Config:
        from_attributes = True


class SelectiveDecisionCounts(BaseModel):
    """ADR-034 Enmienda 1: the four numbers every screen and the report must distinguish."""
    confirmed_human: int = 0
    accepted_auto: int = 0
    dismissed: int = 0
    pending_decision: int = 0


class SelectiveReviewSummary(BaseModel):
    document_id: UUID
    document_revision_id: UUID
    finding_count: int
    counts: SelectiveDecisionCounts = Field(default_factory=SelectiveDecisionCounts)
    control_coverage: list[SelectiveCoverageRow] = Field(min_length=20, max_length=20)
    coverage_status: GlobalCoverageStatus = "UNKNOWN"
    page_count: int | None = Field(default=None, exclude_if=lambda value: value is None)
    section_coverage: list[dict[str, Any]] | None = Field(default=None, exclude_if=lambda value: value is None)
    unexamined_controls: list[str] | None = Field(default=None, exclude_if=lambda value: value is None)


class AlertListResponse(BaseModel):
    items: list[AlertResponse]
    total: int
    # Current candidate diagnostics are available even with zero findings
    # and zero HITL items. Missing coverage remains unknown, not compliant.
    selective_reviews: list[SelectiveReviewSummary] | None = Field(default=None, exclude_if=lambda value: value is None)


class AlertHistoryResponse(BaseModel):
    alert_id: str
    items: list[dict[str, Any]]


class BulkOperationResponse(BaseModel):
    processed_count: int
    decision: str | None = None
    warning: str | None = None
    status: str | None = None
    alert_ids: list[str] | None = None


class EvidenceResponse(BaseModel):
    alert_id: str
    evidence_count: int


class DeleteResponse(BaseModel):
    deleted_count: int
