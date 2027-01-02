"""TS-P0D-REPORT-001 - Current State Report read-model contract.

Every section states what it knows, how fresh it is, and how well its facts
trace back to source evidence. A section that has no data says why; it never
carries a synthetic value.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import ClassVar, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from src.analysis.domain.relative_deadline import relative_parts

# v2: Health is the canonical six-category contract (MASTER / ADR-018 2026-09-13 amendment);
# the legacy ADR-018 v0 dimensions and their composite are no longer part of the report.
REPORT_SCHEMA_VERSION = "current-state-report/v2"

# The one user-facing Health vocabulary, in MASTER order.
CANONICAL_HEALTH_CATEGORIES: tuple[str, ...] = ("SCOPE", "BUDGET", "TIME", "TECHNICAL", "LEGAL", "QUALITY")

_CONTRACT = ConfigDict(extra="forbid", frozen=True)


class SectionStatus(StrEnum):
    AVAILABLE = "available"
    EMPTY = "empty"
    UNAVAILABLE = "unavailable"
    NOT_MODELED = "not_modeled"
    ERROR = "error"


class ReportEvidenceTier(StrEnum):
    """How well a section's facts trace back to source evidence."""

    STRONG_LINKED = "strong_linked"
    WEAK_LINKED = "weak_linked"
    UNLINKED = "unlinked"
    UNAVAILABLE = "unavailable"


class AttentionLevel(StrEnum):
    CRITICAL = "critical"
    WARNING = "warning"
    INFO = "info"


class ProjectIdentity(BaseModel):
    model_config = _CONTRACT

    id: UUID
    name: str
    code: str | None = None
    status: str | None = None


class EvidenceBreakdown(BaseModel):
    model_config = _CONTRACT

    strong_linked: int = 0
    weak_linked: int = 0
    unlinked: int = 0


class ReportSectionBase(BaseModel):
    model_config = _CONTRACT

    # Derived sections summarize other sections and have no evidence of their own.
    evidence_assessed_elsewhere: ClassVar[bool] = False

    status: SectionStatus
    status_reason: str | None = None
    source_domain: str
    source_as_of: datetime | None = None
    source_ref: str | None = Field(
        default=None,
        description="Identifier of the single versioned record this section was projected from, when one exists.",
    )
    evidence_tier: ReportEvidenceTier
    evidence_note: str | None = None

    @model_validator(mode="after")
    def _enforce_section_honesty(self) -> ReportSectionBase:
        data = getattr(self, "data", None)
        if self.status is SectionStatus.AVAILABLE:
            if data is None:
                raise ValueError("an available section requires data")
            if self.evidence_tier is ReportEvidenceTier.UNAVAILABLE and not self.evidence_assessed_elsewhere:
                raise ValueError("an available content section must assess its evidence")
            return self
        if data is not None:
            raise ValueError("a section without available data cannot carry data")
        if not self.status_reason:
            raise ValueError("a section without available data must say why")
        if self.evidence_tier is not ReportEvidenceTier.UNAVAILABLE:
            raise ValueError("a section without available data cannot claim evidence linkage")
        return self


# ---------------------------------------------------------------------------
# Documents
# ---------------------------------------------------------------------------


class DocumentRevisionRef(BaseModel):
    """One immutable revision of a document, identified by its content hash."""

    model_config = _CONTRACT

    revision_id: UUID
    rev_no: int = Field(description="Position in the document's revision history (1 = the first upload).")
    blob_hash: str = Field(description="SHA-256 of the exact stored bytes of this revision.")


class DocumentItem(BaseModel):
    model_config = _CONTRACT

    id: UUID
    filename: str
    document_type: str
    upload_status: str = Field(description="Raw document lifecycle status as stored.")
    processing_status: str = Field(
        description="Polling status as the documents list API normalizes it (its 'parsed' includes analyzed)."
    )
    lifecycle_status: str = Field(
        description=(
            "Lifecycle state as the Documents tab labels it: uploaded, processing, parsed, "
            "analysis_pending, analyzed or error."
        )
    )
    version: int
    uploaded_at: datetime | None = None
    parsed_at: datetime | None = None
    trusted_revision: DocumentRevisionRef | None = Field(
        default=None,
        description=(
            "The revision a human approved and the project's trusted analysis (Health, Coherence) "
            "rests on. Null until a revision has been approved."
        ),
    )
    pending_revision: DocumentRevisionRef | None = Field(
        default=None,
        description=(
            "A newer revision that has been analysed but not approved yet. Nothing in this report "
            "is derived from it."
        ),
    )


class DocumentsData(BaseModel):
    model_config = _CONTRACT

    total: int
    by_processing_status: dict[str, int]
    by_lifecycle_status: dict[str, int]
    by_type: dict[str, int]
    counts_are_partial: bool = Field(
        default=False,
        description=(
            "True when by_processing_status/by_lifecycle_status/by_type cover only the documents "
            "that could be loaded, not total."
        ),
    )
    items: list[DocumentItem]
    truncated: bool = False


class DocumentsSection(ReportSectionBase):
    data: DocumentsData | None = None


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------


class HealthCategoryItem(BaseModel):
    """One canonical Health category, from the single-document coverage (ADR-024)."""

    model_config = _CONTRACT

    category: str
    state: str = Field(description="present | insufficient_evidence. There is no numeric score.")
    evidence_count: int = Field(ge=0)
    missing_data: list[str] = Field(default_factory=list)
    gap: str | None = Field(default=None, description="Actionable next step for a category without evidence.")


class HealthData(BaseModel):
    """User-facing Health: exactly the six canonical categories, in MASTER order.

    The legacy ADR-018 v0 dimensions (contract/risk/documentation/governance) and their composite
    stay internal Health inputs; they are not a competing user-facing taxonomy, and no composite is
    reported until a canonical six-category roll-up exists.
    """

    model_config = _CONTRACT

    computed_at: datetime
    evidence_granularity: str = Field(description="clause | document: what the evidence counts identify.")
    categories: list[HealthCategoryItem]

    @model_validator(mode="after")
    def _exactly_the_canonical_categories(self) -> HealthData:
        if tuple(item.category for item in self.categories) != CANONICAL_HEALTH_CATEGORIES:
            raise ValueError(f"Health categories must be exactly {', '.join(CANONICAL_HEALTH_CATEGORIES)}, in order")
        return self


class HealthSection(ReportSectionBase):
    data: HealthData | None = None


# ---------------------------------------------------------------------------
# Missing evidence (derived from Health and Coherence)
# ---------------------------------------------------------------------------


class MissingEvidenceItem(BaseModel):
    model_config = _CONTRACT

    source_domain: str
    subject: str
    description: str


class MissingEvidenceData(BaseModel):
    model_config = _CONTRACT

    items: list[MissingEvidenceItem]


class MissingEvidenceSection(ReportSectionBase):
    data: MissingEvidenceData | None = None


# ---------------------------------------------------------------------------
# Coherence
# ---------------------------------------------------------------------------


class CoherenceData(BaseModel):
    model_config = _CONTRACT

    score: float | None = None
    score_version: str | None = None
    score_reason: str | None = None
    missing_dimensions: list[str] = Field(default_factory=list)
    sub_scores: dict[str, float | None] = Field(default_factory=dict)
    evaluation_alert_count: int = Field(
        description=(
            "Alerts counted by the coherence evaluation that produced the score. "
            "This can differ from the Alerts section, which lists the project alert register."
        )
    )
    last_activity_at: datetime | None = Field(
        default=None,
        description="Latest project activity considered by the coherence dashboard; not the evaluation time.",
    )


class CoherenceSection(ReportSectionBase):
    data: CoherenceData | None = None


# ---------------------------------------------------------------------------
# Alerts
# ---------------------------------------------------------------------------


class AlertItem(BaseModel):
    model_config = _CONTRACT

    id: UUID
    title: str
    severity: str
    category: str
    status: str
    created_at: datetime
    sla_due_at: datetime | None = None
    overdue: bool
    source_clause_id: UUID | None = None
    evidence_tier: ReportEvidenceTier


class AlertsData(BaseModel):
    model_config = _CONTRACT

    total: int
    open_count: int
    open_by_severity: dict[str, int]
    overdue_open_count: int
    items: list[AlertItem]
    truncated: bool = False
    evidence_breakdown: EvidenceBreakdown


class AlertsSection(ReportSectionBase):
    data: AlertsData | None = None


# ---------------------------------------------------------------------------
# HITL
# ---------------------------------------------------------------------------


class HitlItem(BaseModel):
    model_config = _CONTRACT

    item_id: UUID
    item_type: str
    status: str
    impact_level: str
    confidence: float
    created_at: datetime
    sla_due_date: datetime
    overdue: bool


class HitlData(BaseModel):
    model_config = _CONTRACT

    pending_count: int
    overdue_count: int | None = Field(
        default=None,
        description="Null when not every pending item could be loaded, so the overdue count is unknown.",
    )
    items: list[HitlItem]
    truncated: bool = False


class HitlSection(ReportSectionBase):
    data: HitlData | None = None


# ---------------------------------------------------------------------------
# Budget
# ---------------------------------------------------------------------------


class BudgetLineItem(BaseModel):
    model_config = _CONTRACT

    id: UUID
    name: str
    code: str
    amount: Decimal


class BudgetData(BaseModel):
    model_config = _CONTRACT

    item_count: int
    total_budget: Decimal
    spent_amount: Decimal | None = Field(
        default=None,
        description="Null when real spend is UNKNOWN; it is never substituted with planned budget or zero.",
    )
    spend_recorded: bool = Field(
        description="False while real spend is UNKNOWN; a zero value is never inferred."
    )
    remaining_budget: Decimal | None = Field(
        default=None,
        description="Null when no spend has been recorded, because remaining would merely restate total.",
    )
    currency: str
    notes: list[str]
    items: list[BudgetLineItem]
    truncated: bool = False
    spent_amount_source: str = Field(
        default="UNKNOWN_NO_COST_AUTHORITY", description="No Cost-authoritative spend source is available."
    )
    spent_amount_cost_authority: bool = Field(
        default=False, description="Always false: no Cost-authoritative spend source is available."
    )


class BudgetSection(ReportSectionBase):
    data: BudgetData | None = None


# ---------------------------------------------------------------------------
# WBS
# ---------------------------------------------------------------------------


class WbsItemSummary(BaseModel):
    model_config = _CONTRACT

    id: UUID
    code: str
    name: str
    level: int
    item_type: str | None = None
    planned_start: datetime | None = None
    planned_end: datetime | None = None
    budget_allocated: Decimal | None = None
    evidence_tier: ReportEvidenceTier


class WbsData(BaseModel):
    """The live WBS rows (as GET /projects/{id}/wbs serves them), qualified by WBS authority.

    PC-2a.3: only an approved baseline is approved scope; LEGACY_UNGOVERNED rows are reported as
    "Unapproved / Legacy WBS" and never counted as approved scope, completeness or controlled
    coverage. WBS dates / budgets are never Schedule / Cost authority.
    """

    model_config = _CONTRACT

    authority_state: Literal["NO_WBS", "LEGACY_UNGOVERNED", "APPROVED_BASELINE"]
    approved: bool
    scope_label: str
    baseline_no: int | None = None
    approved_scope_item_count: int = Field(description="Items of the current approved baseline; 0 unless approved.")
    unapproved_item_count: int = Field(description="Live items that are not approved scope (legacy rows).")
    dates_schedule_authority: bool = Field(
        default=False, description="Always false: WBS dates are not Schedule authority."
    )
    budget_cost_authority: bool = Field(default=False, description="Always false: WBS budgets are not Cost authority.")

    item_count: int
    root_count: int
    leaf_count: int
    max_level: int
    by_item_type: dict[str, int]
    items_with_budget: int
    items_with_planned_dates: int = Field(description="Items with both a planned start and a planned end.")
    roots: list[WbsItemSummary]
    truncated: bool = False
    evidence_breakdown: EvidenceBreakdown


class WbsSection(ReportSectionBase):
    data: WbsData | None = None


# ---------------------------------------------------------------------------
# Stakeholders and RACI
# ---------------------------------------------------------------------------


class StakeholderItem(BaseModel):
    model_config = _CONTRACT

    id: UUID
    name: str | None = None
    role: str | None = None
    organization: str | None = None
    quadrant: str | None = None
    evidence_tier: ReportEvidenceTier


class StakeholdersData(BaseModel):
    model_config = _CONTRACT

    total: int
    key_player_count: int | None = Field(
        default=None,
        description="Null when not every stakeholder could be loaded, so the count is unknown.",
    )
    by_quadrant: dict[str, int]
    counts_are_partial: bool = Field(
        default=False,
        description="True when by_quadrant covers only the stakeholders that could be loaded, not total.",
    )
    items: list[StakeholderItem]
    truncated: bool = False
    evidence_breakdown: EvidenceBreakdown


class StakeholdersSection(ReportSectionBase):
    data: StakeholdersData | None = None


class RaciTaskItem(BaseModel):
    model_config = _CONTRACT

    task_code: str
    task_name: str
    accountable: list[str]
    responsible: list[str]
    assignment_count: int
    verified_count: int


class RaciData(BaseModel):
    model_config = _CONTRACT

    task_count: int
    assignment_count: int
    verified_assignment_count: int
    tasks_without_accountable: int
    tasks: list[RaciTaskItem]
    truncated: bool = False


class RaciSection(ReportSectionBase):
    data: RaciData | None = None



# ---------------------------------------------------------------------------
# N11 — Proposed decisions (not an approved risk register or project baseline)
# ---------------------------------------------------------------------------


class DecisionProposalItem(BaseModel):
    model_config = _CONTRACT

    analysis_id: UUID
    document_id: UUID
    revision_id: UUID
    source_document_id: UUID
    source_revision_id: UUID
    title: str
    proposed_action: str
    priority_proposal: str
    risk_impact: str | None = None
    clause_ref: str | None = None
    source_quote: str | None = None
    source_verification: Literal["REQUIRES_SOURCE_VALIDATION"] = "REQUIRES_SOURCE_VALIDATION"
    status: Literal["PROPOSED_REQUIRES_HUMAN_REVIEW"] = "PROPOSED_REQUIRES_HUMAN_REVIEW"


class DecisionProposalsData(BaseModel):
    model_config = _CONTRACT

    items: list[DecisionProposalItem]


class DecisionProposalsSection(ReportSectionBase):
    data: DecisionProposalsData | None = None


def _unavailable_decisions() -> DecisionProposalsSection:
    return DecisionProposalsSection(
        status=SectionStatus.UNAVAILABLE,
        status_reason="N11 decisions have not been read from trusted, current source revisions.",
        source_domain="analysis",
        evidence_tier=ReportEvidenceTier.UNAVAILABLE,
    )


# ---------------------------------------------------------------------------
# ProjectGraph — provisional cross-document source discrepancies
# ---------------------------------------------------------------------------


class SourceDiscrepancyEvidence(BaseModel):
    """One pinned source of a two-sided, unapproved cross-document comparison."""

    model_config = _CONTRACT

    role: Literal["verified_document_quote", "original_source_row"]
    document_id: UUID
    revision_id: UUID
    source_locator: str = Field(min_length=1)
    family: Literal["budget", "schedule"] | None = None
    source_quote: str | None = None
    source_quote_sha256: str | None = None
    blob_sha256: str | None = None
    unit_sha256: str | None = None


class SourceDiscrepancyItem(BaseModel):
    model_config = _CONTRACT

    rule_id: str
    summary: str
    state: Literal["PROVISIONAL"]
    scored: Literal[False]
    requires_human_review: Literal[True]
    compared_values: dict[str, str | float | int]
    sources: tuple[SourceDiscrepancyEvidence, ...] = Field(min_length=2, max_length=3)

    @model_validator(mode="after")
    def _enforce_source_evidence(self) -> SourceDiscrepancyItem:
        if relative_parts(self.model_dump(mode="json")) is None:
            raise ValueError("one verified quote and one original XLSX row are mandatory; a relative deadline requires both literal premises")
        return self


class SourceDiscrepanciesData(BaseModel):
    model_config = _CONTRACT

    items: list[SourceDiscrepancyItem]


class SourceDiscrepanciesSection(ReportSectionBase):
    data: SourceDiscrepanciesData | None = None


def _unavailable_discrepancies() -> SourceDiscrepanciesSection:
    return SourceDiscrepanciesSection(
        status=SectionStatus.UNAVAILABLE,
        status_reason="ProjectGraph has not produced a current, dual-source provisional comparison.",
        source_domain="project_graph",
        evidence_tier=ReportEvidenceTier.UNAVAILABLE,
    )


# ---------------------------------------------------------------------------
# Not-modeled domains
# ---------------------------------------------------------------------------


class NotModeledSection(ReportSectionBase):
    data: None = None


# ---------------------------------------------------------------------------
# Evidence quality and executive summary (derived)
# ---------------------------------------------------------------------------


class EvidenceQualityRow(BaseModel):
    model_config = _CONTRACT

    section_key: str
    status: SectionStatus
    evidence_tier: ReportEvidenceTier
    evidence_note: str | None = None


class EvidenceQualityData(BaseModel):
    model_config = _CONTRACT

    rows: list[EvidenceQualityRow]
    available_section_tiers: EvidenceBreakdown


class EvidenceQualitySection(ReportSectionBase):
    evidence_assessed_elsewhere: ClassVar[bool] = True

    data: EvidenceQualityData | None = None


class AttentionItem(BaseModel):
    model_config = _CONTRACT

    kind: str
    level: AttentionLevel
    message: str
    section_key: str


class ExecutiveSummaryData(BaseModel):
    model_config = _CONTRACT

    attention_items: list[AttentionItem]
    document_count: int | None = None
    parsed_document_count: int | None = Field(
        default=None, description="Documents whose polling status is 'parsed' (includes analyzed documents)."
    )
    analyzed_document_count: int | None = Field(
        default=None, description="Documents whose analysis completed; null when document counts are partial."
    )
    awaiting_analysis_document_count: int | None = Field(
        default=None,
        description="Parsed documents not yet analyzed (parsed or analysis_pending); null when counts are partial.",
    )
    error_section_keys: list[str]
    unavailable_section_keys: list[str]
    not_modeled_section_keys: list[str]


class ExecutiveSummarySection(ReportSectionBase):
    evidence_assessed_elsewhere: ClassVar[bool] = True

    data: ExecutiveSummaryData | None = None


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------


class CurrentStateSections(BaseModel):
    model_config = _CONTRACT

    executive_summary: ExecutiveSummarySection
    documents: DocumentsSection
    health: HealthSection
    missing_evidence: MissingEvidenceSection
    coherence: CoherenceSection
    alerts: AlertsSection
    hitl: HitlSection
    budget: BudgetSection
    wbs: WbsSection
    stakeholders: StakeholdersSection
    raci: RaciSection
    risks: NotModeledSection
    obligations: NotModeledSection
    schedule: NotModeledSection
    decision_proposals: DecisionProposalsSection = Field(default_factory=_unavailable_decisions)
    source_discrepancies: SourceDiscrepanciesSection = Field(default_factory=_unavailable_discrepancies)
    evidence_quality: EvidenceQualitySection


class CurrentStateReport(BaseModel):
    """Current project state, projected at ``generated_at`` from authoritative reads."""

    model_config = _CONTRACT

    report_schema_version: str = REPORT_SCHEMA_VERSION
    generated_at: datetime
    project: ProjectIdentity
    content_fingerprint: str = Field(
        description=(
            "sha256 over project identity and section content, excluding generated_at. "
            "Two reports with the same fingerprint describe the same state."
        )
    )
    sections: CurrentStateSections


__all__ = [
    "CANONICAL_HEALTH_CATEGORIES",
    "REPORT_SCHEMA_VERSION",
    "AlertItem",
    "AlertsData",
    "AlertsSection",
    "AttentionItem",
    "AttentionLevel",
    "BudgetData",
    "BudgetLineItem",
    "BudgetSection",
    "CoherenceData",
    "CoherenceSection",
    "CurrentStateReport",
    "CurrentStateSections",
    "DocumentItem",
    "DocumentsData",
    "DocumentsSection",
    "EvidenceBreakdown",
    "EvidenceQualityData",
    "EvidenceQualityRow",
    "EvidenceQualitySection",
    "ExecutiveSummaryData",
    "ExecutiveSummarySection",
    "HealthCategoryItem",
    "HealthData",
    "HealthSection",
    "HitlData",
    "HitlItem",
    "HitlSection",
    "MissingEvidenceData",
    "MissingEvidenceItem",
    "MissingEvidenceSection",
    "NotModeledSection",
    "ProjectIdentity",
    "RaciData",
    "RaciSection",
    "RaciTaskItem",
    "ReportEvidenceTier",
    "ReportSectionBase",
    "SectionStatus",
    "SourceDiscrepanciesData",
    "SourceDiscrepanciesSection",
    "SourceDiscrepancyEvidence",
    "SourceDiscrepancyItem",
    "StakeholderItem",
    "StakeholdersData",
    "StakeholdersSection",
    "WbsData",
    "WbsItemSummary",
    "WbsSection",
]
