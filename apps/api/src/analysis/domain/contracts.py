"""FROZEN domain contracts for the analysis graph (ADR-013 / TASK-V3-013-01).

Test Suite ID: TS-UD-V3-013-001.

These Pydantic v2 value objects are the canonical validation boundary between
the JSON-compatible Tier-1 LangGraph state and persisted/consumed Tier-2
``DocumentArtifact`` values (ADR-017). The live ``ProjectState`` deliberately
remains JSON-shaped because LangGraph checkpoints serialise it directly; nodes
normalise their emitted payloads before the artifact boundary.

FROZEN CONTRACT — do not add/rename/remove fields without re-freezing and
notifying every implementer. Multi-agent execution (Codex/Gemini/DeepSeek) relies
on this stability; a contract change mid-flight means STOP + re-broadcast.

Field sets are informed by the current extractor output
(``analysis/domain/ai_extraction.py``, ``analysis/domain/prompts.py``) and the six
canonical Coherence categories, so migration churn in TASK-V3-013-04 is minimal.

Conventions:
- ``extra="forbid"`` — unknown keys are a hard error, so extractor drift is caught
  at the boundary (ADR-013 "no silent drift").
- ``frozen=True`` on value objects — immutable, per the project immutability rule.
- Optional fields default to ``None`` so partial extraction still validates; missing
  data is ``None``, never fabricated (INV-1 / ADR-009 honest nulls).
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from src.analysis.domain.documentation_health import DocumentationHealthSignal
from src.budget_forecast.summary import BudgetSourceExclusion
from src.health.domain.source_approval import (
    ApprovedBudgetRow,
    ApprovedScheduleRow,
    HealthSourceUse,
)

# Schema-visible versioning prevents persisted/API payload consumers from
# accepting contract drift silently.
PAYLOAD_CONTRACT_VERSION: Final[str] = "v1"
_VALUE_OBJECT = ConfigDict(
    extra="forbid",
    frozen=True,
    json_schema_extra={"x-contract-version": PAYLOAD_CONTRACT_VERSION},
)


class Severity(StrEnum):
    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


class CoherenceCategory(StrEnum):
    """The six canonical product categories (+ ``general`` fallback)."""

    SCOPE = "SCOPE"
    BUDGET = "BUDGET"
    TIME = "TIME"
    QUALITY = "QUALITY"
    TECHNICAL = "TECHNICAL"
    LEGAL = "LEGAL"
    GENERAL = "general"


class RiskItem(BaseModel):
    """A contract risk (N4). ``severity`` is canonical; ``impact`` is the legacy
    extractor field, normalized into ``severity`` on construction until
    TASK-V3-013-04 updates the extractors to emit ``severity`` directly."""

    model_config = _VALUE_OBJECT

    title: str
    description: str
    category: str = "general"
    severity: Severity | None = None
    # A persisted N4 model proposal. It remains separate from the human- or
    # rule-validated severity and is never a Score input by itself.
    # Keep both fields absent from legacy serialized risks.  The serialized
    # risk is an identity input for existing HITL memberships, so ``null`` is
    # not equivalent to a field that pre-dated this additive N4 proposal.
    # The N4 bridge writes both fields explicitly for every N4 candidate.
    severity_proposed: Severity | None = Field(default=None, exclude_if=lambda v: v is None)
    severity_status: Literal["PROPOSED_UNVALIDATED", "UNASSESSED"] | None = Field(
        default=None,
        exclude_if=lambda v: v is None,
    )
    impact: Severity | None = None
    likelihood: Severity | None = None
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    clause_ref: str | None = None
    source: str | None = None
    # N4 proposes a mitigation; N11 may use it, but human approval is still required.
    mitigation_suggestion: str | None = None
    # Traceability (separate from the generated ``description``): the exact contract text a finding rests on. ``source_quote`` is
    # set ONLY when ``source_quote_status`` is VERIFIED (found verbatim in the document, see risk_provenance); otherwise it is None
    # and the status says why. ``clause_ref`` stays the extractor's own clause label.
    source_quote: str | None = None
    source_quote_status: str | None = None
    # JV1-A7: page evidence is optional and only set when a page map located the
    # quote; never inferred. ``page_verification_status`` separates an exact N2
    # projection match from a page-verified citation of the original document.
    # Omit absent fields from serialized artifacts: historical canonical risk
    # identity must not change merely because the optional schema grew.
    page_number: int | None = Field(default=None, ge=1, exclude_if=lambda v: v is None)
    source_locator: str | None = Field(default=None, exclude_if=lambda v: v is None)
    page_verification_status: str | None = Field(default=None, exclude_if=lambda v: v is None)
    # WP3 global proposals: additive JSON payload fields, never canonical
    # severity or evidence attestation. Legacy risk identity stays unchanged.
    finding_type: Literal["RIESGO", "INCOHERENCIA", "AUSENCIA"] | None = Field(
        default=None, exclude_if=lambda v: v is None,
    )
    epc_control_id: str | None = Field(default=None, exclude_if=lambda v: v is None)
    negotiation_ask: str | None = Field(default=None, exclude_if=lambda v: v is None)
    cross_check_status: str | None = Field(default=None, exclude_if=lambda v: v is None)
    supporting_quotes: list[str] | None = Field(default=None, exclude_if=lambda v: v is None)
    sections_reviewed: list[str] | None = Field(default=None, exclude_if=lambda v: v is None)
    source_evidence_status: str | None = Field(default=None, exclude_if=lambda v: v is None)
    verification_citations: list[dict[str, Any]] | None = Field(default=None, exclude_if=lambda v: v is None)
    verification_warnings: list[dict[str, Any]] | None = Field(default=None, exclude_if=lambda v: v is None)

    @model_validator(mode="before")
    @classmethod
    def _severity_from_impact(cls, data: object) -> object:
        if isinstance(data, dict) and data.get("severity") is None and data.get("impact") is not None:
            return {**data, "severity": data["impact"]}
        return data

    @model_validator(mode="after")
    def _proposed_severity_status_is_honest(self) -> RiskItem:
        if self.severity_proposed is not None:
            if self.severity_status == "PROPOSED_UNVALIDATED":
                return self
            return self.model_copy(update={"severity_status": "PROPOSED_UNVALIDATED"})
        # An explicit N4 unknown proposal must remain visible as UNASSESSED,
        # while a pre-N4 risk that never carried these fields stays unchanged.
        if self.severity_status == "PROPOSED_UNVALIDATED":
            return self.model_copy(update={"severity_status": "UNASSESSED"})
        return self


class WbsActivity(BaseModel):
    """A WBS / schedule activity (N5). Schedule fields stay optional until
    schedule ingestion (ADR-018 v1) makes dates/duration first-class."""

    model_config = _VALUE_OBJECT

    code: str
    name: str
    description: str | None = None
    # N5/N15: a source-bound WBS element must preserve a literal passage.
    # Missing source quotes remain unverified and require human review.
    source_quote: str | None = None
    level: int | None = Field(default=None, ge=0)
    parent_code: str | None = None
    budget_allocated: float | None = None
    start_date: str | None = None
    end_date: str | None = None
    predecessor_id: str | None = None
    status: str | None = None
    duration_days: float | None = Field(default=None, ge=0.0)
    percent_complete: float | None = Field(default=None, ge=0.0, le=100.0)


class BudgetItem(BaseModel):
    """A budget / BOM line item (N9)."""

    model_config = _VALUE_OBJECT

    name: str
    amount: float = 0.0
    currency: str = "EUR"
    category: str | None = None
    quantity: float | None = None
    unit: str | None = None
    unit_price: float | None = None
    cost_code: str | None = None


class Citation(BaseModel):
    """A validated source citation (N15)."""

    model_config = _VALUE_OBJECT

    type: str
    item: str
    quote: str
    found_in_source: bool


class CoherenceFinding(BaseModel):
    """A single coherence signal/finding (N8). ``score`` is on the 0–100 product
    scale; ``None`` means insufficient evidence (never 0 — INV-1)."""

    model_config = _VALUE_OBJECT

    category: str
    message: str
    rule_id: str | None = None
    severity: Severity | None = None
    score: float | None = Field(default=None, ge=0.0, le=100.0)
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    evidence_ref: str | None = None


class StructuredSource(BaseModel):
    """Frozen identity of the structured (XLSX) source a candidate speaks for (ADR-032).

    Present only on a structured trust candidate (Budget/Schedule); it pins the immutable
    revision bytes and the parser output the human decision applies to. A candidate that
    carries it is never ProjectGraph, Coherence or analytic-materialization input.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    family: Literal["budget", "schedule"]
    blob_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    parser_id: str = Field(min_length=1, max_length=120)
    parser_version: str = Field(min_length=1, max_length=40)
    row_count: int = Field(ge=0)
    content_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    health_use: HealthSourceUse | None = None
    health_schedule_rows: tuple[ApprovedScheduleRow, ...] = ()
    health_budget_rows: tuple[ApprovedBudgetRow, ...] = ()
    health_budget_exclusions: tuple[BudgetSourceExclusion, ...] = ()
    health_budget_filename: str | None = None


class DocumentArtifact(BaseModel):
    """Typed Tier-1 → Tier-2 contract (ADR-017): the analysis output for ONE
    document, consumed by the ProjectGraph and immutable once emitted."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        json_schema_extra={"x-contract-version": PAYLOAD_CONTRACT_VERSION},
    )

    document_id: str
    document_revision_id: str | None = None  # ADR-015 temporal lineage
    doc_type: str
    document_category: str | None = None
    extracted_risks: list[RiskItem] = Field(default_factory=list)
    extracted_wbs: list[WbsActivity] = Field(default_factory=list)
    bom_items: list[BudgetItem] = Field(default_factory=list)
    citations: list[Citation] = Field(default_factory=list)
    coherence_findings: list[CoherenceFinding] = Field(default_factory=list)
    documentation_health_signal: DocumentationHealthSignal | None = None
    confidence_score: float | None = Field(default=None, ge=0.0, le=1.0)
    pii_redaction_count: int = Field(default=0, ge=0)
    # ADR-032 (additive, optional): structured-source trust candidate identity.
    structured_source: StructuredSource | None = None
    # Additive, optional N11 proposal snapshot: never a trusted decision or approval.
    decision_snapshot: dict[str, Any] | None = None
    # Additive run diagnostic; it is not evidence or a trusted decision.
    # Absent on legacy artifacts so their serialized identity is unchanged.
    n4_review_diagnostics: dict[str, Any] | None = Field(default=None, exclude_if=lambda v: v is None)
    # ADR-034: immutable candidate/projection lineage in the existing JSON payload.
    selective_review: dict[str, Any] | None = Field(default=None, exclude_if=lambda v: v is None)


__all__ = [
    "PAYLOAD_CONTRACT_VERSION",
    "Severity",
    "CoherenceCategory",
    "RiskItem",
    "WbsActivity",
    "BudgetItem",
    "Citation",
    "CoherenceFinding",
    "StructuredSource",
    "DocumentArtifact",
]
