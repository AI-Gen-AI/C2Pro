from __future__ import annotations

from typing import Annotated, Any, TypedDict

from langchain_core.messages import BaseMessage
from langgraph.graph.message import add_messages

from src.analysis.domain.documentation_health import DocumentationHealthSignal
from src.analysis.domain.node_result import NodeResult, merge_node_results
from src.core.json_types import JsonDict

Risk = JsonDict
Task = JsonDict
StakeholderDict = dict[str, Any]
RaciEntry = dict[str, Any]
CoherenceBreakdown = dict[str, float | None]
BomEntry = JsonDict


class ProjectState(TypedDict):
    # ── Original fields (N3 router, N4 risk, N5 wbs, N12 critique, N13/14 HITL, N17 save) ──
    project_id: str
    document_id: str
    document_text: str
    # Server-issued per-document, per-generation UAT authorization. Never a
    # client flag; only the dedicated N4-only worker may populate this field.
    n4_only_pilot: dict[str, Any] | None
    doc_type: str
    messages: Annotated[list[BaseMessage], add_messages]
    extracted_risks: list[Risk]
    # Internal, bounded exception class from N4 ToolResult failure. Never
    # include model/provider error text or credentials in persisted lineage.
    risk_extraction_error_type: str | None
    # WBS 1.2: zero valid candidates are not a provider failure or an
    # independently established absence of contract risk.
    risk_extraction_outcome: str | None
    analysis_blocker_code: str | None  # safe machine code, never raw model data
    # N4 V4 opt-in: input-window coverage and proposed source evidence, never
    # an original-PDF citation or semantic completeness certificate.
    n4_incremental_run_id: str | None
    n4_incremental_source_sha256: str | None
    n4_incremental_window_coverage: dict[str, Any] | None
    # JV1-A7: N4Coverage (n4-coverage-v1) incl. open gaps, and the literal
    # cross-reference register. Proposals for human review, never certificates.
    n4_coverage: dict[str, Any] | None
    n4_reference_register: list[dict[str, Any]]
    n4_candidate_provenance: list[dict[str, Any]]
    n4_review_diagnostics: dict[str, Any] | None  # private, run-pinned WP3b result
    selective_review_completed: bool  # ADR-034 proposal and alert transaction committed
    # Pre-HITL literal source matching in the N2 analysis projection, not
    # original PDF authenticity or legal-semantic validation.
    risk_pre_hitl_evidence_passed: bool | None
    risk_pre_hitl_evidence_rows: list[dict[str, Any]]
    extracted_wbs: list[Task]
    confidence_score: float | None
    critique_notes: str
    human_feedback: str
    retry_count: int
    tenant_id: str | None
    thread_id: str | None
    # C2PRO P0b HITL review UX hotfix: the document's own filename, already
    # available on the Document row _run_analysis_graph_best_effort reads --
    # threaded through so human_interrupt_node can give a HITL reviewer a
    # real decision title ("Approve analysis of contract.pdf") instead of a
    # bare document_id. Never fabricated; absent (None) if unknown.
    document_filename: str | None
    analysis_id: str | None
    # C2PRO Lane C PR-C2: the document revision this run is pinned to (from the
    # #711 processing authority). Binds the #714 artifact to its revision and
    # lets N12 consult the temporal-review seam. None when no authority pins it.
    document_revision_id: str | None
    # Server-minted parser coverage and exact-text lineage for the pinned
    # revision; absent for previews, older ingestion, and unverified parsers.
    n12_source_attestation: dict[str, str] | None
    # N4 can analyze revision-pinned stored parser text provisionally even
    # when N12 full-original-source coverage is expressly UNVERIFIED.
    n4_source_identity: dict[str, Any] | None
    # Why the temporal-review seam did or did not require approval (N12).
    temporal_review_reason: str
    human_approval_required: bool
    # C2PRO P0b true-resume hotfix: the explicit decision a human supplied
    # via Command(resume=...), consumed from interrupt()'s return value in
    # human_interrupt_node. "approve" | "reject" | "" (undecided). This is
    # what routes N13's outgoing conditional edge -- previously a resumed
    # run kept no record of the decision at all, so approval and rejection
    # were indistinguishable downstream.
    human_decision: str
    workflow_terminated: bool
    termination_reason: str
    # C2PRO P0b crash-safe resume V3: which ATTEMPT of which operation this
    # run belongs to (operation_id/attempt_id/owner_token/fencing_token/
    # decision_revision). Every descendant checkpoint therefore belongs to
    # exactly one attempt, so a superseded attempt's descendants can never
    # be mistaken for the current one's.
    resume_provenance: dict[str, str]
    force_full_pipeline: bool
    # C2PRO #714: exact candidate envelope (artifact_id / artifact_version /
    # artifact_hash) a HITL review binds to, when known before N13.
    candidate_binding: dict[str, object]

    # ── N1: Document Ingestion ──
    document_parsed: bool
    document_category: str  # SCOPE / BUDGET / TIME / QUALITY / TECHNICAL / LEGAL

    # ── N2: PII Anonymizer ──
    anonymized_text: str
    pii_anonymization_complete: bool
    pii_redactions: list[dict[str, Any]]

    # ── N6: Stakeholder Extractor ──
    extracted_stakeholders: list[StakeholderDict]

    # ── N7: RACI Generator ──
    raci_matrix: list[RaciEntry]

    # ── N8: Coherence Scorer ──
    coherence_score: int | float | None
    coherence_score_version: str | None
    coherence_reason: str | None
    coherence_missing_dimensions: list[str]
    coherence_breakdown: CoherenceBreakdown
    # Canonical XLSX observations, NOT approved budget/schedule baseline.
    project_source_evidence: dict[str, Any]

    # ── N8b: Single-document assessment (ADR-024 / P0b L4-3) ──
    # Versioned artifact produced ONCE at N8 (where canonical Clause[] + FindingSignal[]
    # coexist) and persisted verbatim by N17 into analyses.result_json.
    # None => the assessment did not run for this document (honest unavailable).
    single_document_assessment: dict[str, Any] | None

    # ── N9: Budget Parser (extended) ──
    bom_items: list[BomEntry]

    # ── N10: Knowledge Graph Builder ──
    knowledge_graph_nodes: list[dict[str, Any]]
    knowledge_graph_edges: list[dict[str, Any]]

    # ── N11: Decision Intelligence ──
    decision_package: dict[str, Any]

    # ── N15: Citation Validator ──
    citations: list[JsonDict]
    citation_validation_passed: bool

    # ── N16: Final Assembler ──
    final_report: dict[str, Any]
    node_results: Annotated[list[NodeResult[object]], merge_node_results]
    documentation_health_signal: DocumentationHealthSignal | None
