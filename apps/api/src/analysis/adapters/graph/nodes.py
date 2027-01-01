"""
LangGraph nodes (N3–N5, N9, N12–N14, N17).

Thin adapter wrappers — every node now only (1) reads from the LangGraph
state, (2) invokes a use case or domain service, and (3) writes results
back to the state. Business logic and LLM prompts live under
`src.analysis.domain` / `src.analysis.application`.

Refers to EPIC-CORE-DECOUPLE / TASK-IMPL-010 Phase 3.
"""

from __future__ import annotations

import os
from typing import Any, cast
from uuid import UUID

import structlog
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableConfig
from langgraph.types import interrupt

from src.analysis.adapters.graph.dependencies import (
    get_ai_service,
    get_hitl_service_for_graph,
)
from src.analysis.adapters.graph.nodes_extended import (
    _failed_node_result,
    _maybe_await,
    _ok_node_result,
    _persist_node_error,
)
from src.analysis.adapters.graph.review_lineage import (
    claim_review_lineage_for_current_attempt,
)
from src.analysis.adapters.graph.review_source_references import (
    bind_risk_alert_source_references,
    grounded_review_source_references,
    review_risk_clause_codes,
)
from src.analysis.adapters.graph.schema import ProjectState
from src.analysis.application.classify_document_use_case import (
    ClassifyDocumentCommand,
    ClassifyDocumentUseCase,
)
from src.analysis.application.critique_extraction_use_case import (
    CritiqueExtractionCommand,
    CritiqueExtractionUseCase,
)
from src.analysis.domain.ai_extraction import (
    AIExtractionPort,
    CritiqueExtractionService,
    DeterministicRiskRulesService,
    DeterministicWbsRulesService,
)
from src.analysis.domain.ai_source_text import llm_document_text
from src.analysis.domain.contracts import RiskItem, WbsActivity
from src.analysis.domain.n12_source_attestation import is_n12_source_attestation_valid
from src.analysis.domain.node_result import ErrorRecord, NodeResult, NodeStatus
from src.analysis.domain.prompts import DOC_TYPES
from src.analysis.domain.risk_provenance import classify_quote
from src.core.ai.document_egress import bind_document_egress
from src.core.ai.document_egress_policy import EgressBlocked, EgressPath
from src.core.database import get_session_with_tenant
from src.core.processing_authority import fence_current
from src.documents.adapters.persistence.sqlalchemy_document_repository import (
    SqlAlchemyDocumentRepository,
)
from src.shared_kernel.enums import AlertSeverity
from src.temporal.application.project_snapshot_trigger import (
    record_project_event_and_enqueue_snapshot,
)
from src.temporal.domain.project_snapshot import SnapshotTrigger

# Stateless domain services (reusable across requests)
_risk_rules = DeterministicRiskRulesService()
_wbs_rules = DeterministicWbsRulesService()
_critique_service = CritiqueExtractionService()
logger = structlog.get_logger()
MIN_EXTRACTABLE_TEXT_CHARS = 8


def _meaningful_text_length(text: str | None) -> int:
    return len("".join((text or "").split()))


def _has_extractable_text(text: str | None) -> bool:
    return _meaningful_text_length(text) >= MIN_EXTRACTABLE_TEXT_CHARS


def _insufficient_extractable_text_message() -> str:
    return "No extractable text — document may be scanned; OCR required"


def _tool_error_detail(exc: Exception, *, max_length: int = 300) -> str:
    detail = str(exc).replace("\n", " ").strip()
    if len(detail) > max_length:
        return f"{detail[:max_length]}..."
    return detail


def _mark_risk_extraction_honest_failure(
    state: ProjectState,
    *,
    reason: str,
    exc: Exception | None = None,
) -> ProjectState:
    # No risk was measured on this attempt. Neither a synthetic score nor a
    # value left by an earlier attempt or by the tool describes zero risks.
    state["confidence_score"] = None
    state["extracted_risks"] = []
    # A failed provider is not a reviewable risk candidate. Stop before N12
    # and the human interrupt so no phantom HITL item can be presented.
    state["workflow_terminated"] = True
    state["termination_reason"] = "risk_extraction_unassessed"
    state["human_approval_required"] = False
    error_type = type(exc).__name__ if exc is not None else None
    error_detail = _tool_error_detail(exc) if exc is not None else None
    message = reason
    if error_type and error_detail:
        message = f"{reason}; {error_type}: {error_detail}"
    state["critique_notes"] = message
    state["messages"].append(AIMessage(content=message))
    logger.warning(
        "risk_extraction_honest_failure",
        reason=reason,
        error_type=error_type,
        error_detail=error_detail,
        project_id=state.get("project_id"),
        document_id=state.get("document_id"),
    )
    return state


def _append_risk_extraction_summary(state: ProjectState) -> None:
    input_chars = len(state.get("document_text") or "")
    risks_emitted = len(state.get("extracted_risks") or [])
    state["messages"].append(
        AIMessage(
            content=(
                f"N4 risk_extractor: input_doc_chars={input_chars} "
                f"risks_emitted={risks_emitted}"
            )
        )
    )

_RISK_LEGACY_KEYS = {
    "summary",
    "probability",
    "mitigation_suggestion",
    "source_text_snippet",
    "risk_score",
    "immediate_alert",
}
_WBS_LEGACY_KEYS = {"item_type", "confidence"}


def _unexpected_contract_keys(
    item: dict[str, Any],
    *,
    allowed: set[str],
    legacy: set[str],
) -> set[str]:
    return set(item) - allowed - legacy


def _risk_contract_item(item: RiskItem | dict[str, Any], document_text: str | None = None) -> RiskItem:
    if isinstance(item, RiskItem):
        return item
    unknown = _unexpected_contract_keys(
        item,
        allowed=set(RiskItem.model_fields),
        legacy=_RISK_LEGACY_KEYS,
    )
    if unknown:
        raise ValueError(f"risk_extractor emitted unknown contract fields: {sorted(unknown)}")
    data = {key: item[key] for key in RiskItem.model_fields if key in item}
    if not data.get("description") and item.get("summary"):
        data["description"] = item["summary"]
    if not data.get("description") and data.get("title"):
        data["description"] = data["title"]
    if not data.get("likelihood") and item.get("probability"):
        data["likelihood"] = item["probability"]
    # The source field is a legacy citation alias, not independent provenance.
    # Never retain a raw model quote here when classify_quote rejected it: N8
    # previously read source first and could resurface invented text as evidence.
    claimed_quote = (
        item.get("source_quote") or item.get("source_text_snippet") or item.get("source")
    )
    verified_quote, quote_status = classify_quote(claimed_quote, document_text)
    data["source_quote"], data["source_quote_status"] = verified_quote, quote_status
    data["source"] = verified_quote
    return RiskItem.model_validate(data)


def _risk_contract_payload(item: RiskItem | dict[str, Any], document_text: str | None = None) -> dict[str, Any]:
    return _risk_contract_item(item, document_text).model_dump(mode="python")


def _wbs_contract_item(item: WbsActivity | dict[str, Any]) -> WbsActivity:
    if isinstance(item, WbsActivity):
        return item
    unknown = _unexpected_contract_keys(
        item,
        allowed=set(WbsActivity.model_fields),
        legacy=_WBS_LEGACY_KEYS,
    )
    if unknown:
        raise ValueError(f"wbs_extractor emitted unknown contract fields: {sorted(unknown)}")
    data = {key: item[key] for key in WbsActivity.model_fields if key in item}
    return WbsActivity.model_validate(data)


def _wbs_contract_payload(item: WbsActivity | dict[str, Any]) -> dict[str, Any]:
    return _wbs_contract_item(item).model_dump(mode="python")


# ── Backwards-compatible shims ──────────────────────────────────────────────
# Kept because legacy facade modules (src.ai.graph) and the TS-ADP-GRAPH-DI-001
# suite import these helpers by name and monkeypatch them at runtime.


async def _classify_doc_type(text: str, tenant_id: str | None) -> str:
    use_case = ClassifyDocumentUseCase(ai=get_ai_service(tenant_id))
    return await use_case.execute(ClassifyDocumentCommand(text=text))


async def _critique_extraction(
    *,
    items: list[dict[str, Any]],
    doc_type: str,
    tenant_id: str | None,
) -> dict[str, str]:
    result = await _critique_service.extract(
        items=items,
        doc_type=doc_type,
        ai=get_ai_service(tenant_id),
    )
    return {"status": result.status, "notes": result.notes}


def _deterministic_contract_risks(text: str) -> list[dict[str, Any]]:
    return _risk_rules.extract(text)


def _deterministic_wbs_items(text: str) -> list[dict[str, Any]]:
    return _wbs_rules.extract(text)


def _map_risk_severity(item: dict[str, Any]) -> AlertSeverity:
    """Map a risk dict to an AlertSeverity enum.

    Backwards-compat shim — legacy tests (tests/ai/test_risk_extractor.py)
    still import this helper by name. Production alert generation now lives
    in ``src.coherence.alert_generator.AlertGenerator``.
    """
    severity_source = item.get("severity") or item.get("impact") or "low"
    severity_value = str(severity_source).lower()
    for candidate in AlertSeverity:
        if candidate.value == severity_value:
            return candidate
    return AlertSeverity.LOW


# ── N3 — Router ─────────────────────────────────────────────────────────────


async def router_node(state: ProjectState) -> ProjectState:
    """N3 — Delegates doc-type classification to ClassifyDocumentUseCase."""
    if state.get("doc_type") in DOC_TYPES:
        state["node_results"] = [
            *state.get("node_results", []),
            _ok_node_result("router", {"doc_type": state["doc_type"]}),
        ]
        return state
    source_text = llm_document_text(state)
    if not _has_extractable_text(source_text):
        state["doc_type"] = "insufficient_extractable_text"
        state["node_results"] = [
            *state.get("node_results", []),
            NodeResult(
                node="router",
                status=NodeStatus.SKIPPED,
                degradation_reason="insufficient_extractable_text",
            ),
        ]
        state["messages"].append(AIMessage(content=_insufficient_extractable_text_message()))
        return state
    try:
        async with bind_document_egress(state, EgressPath.N3):
            use_case = ClassifyDocumentUseCase(ai=get_ai_service(state.get("tenant_id")))
            doc_type = await use_case.execute(ClassifyDocumentCommand(text=source_text))
    except EgressBlocked:
        state["analysis_blocker_code"] = "DOCUMENT_AI_EGRESS_BLOCKED"
        doc_type = "classification_unassessed"
    state["doc_type"] = doc_type
    if doc_type == "classification_unassessed":
        state["node_results"] = [
            *state.get("node_results", []),
            NodeResult(
                node="router",
                status=NodeStatus.DEGRADED,
                degradation_reason="classification_unassessed",
            ),
        ]
        state["messages"].append(
            AIMessage(content="N3 classification unassessed; manual retry required")
        )
        return state
    state["node_results"] = [
        *state.get("node_results", []),
        _ok_node_result("router", {"doc_type": doc_type}),
    ]
    state["messages"].append(AIMessage(content=f"Router doc_type={doc_type}"))
    return state


# ── N4 — Risk Extractor ─────────────────────────────────────────────────────


async def risk_extractor_node(state: ProjectState) -> ProjectState:
    """TS-QA-SWAGGER-ANALYSIS-001: extract risks via AI and fail honestly."""
    if os.getenv("C2PRO_N4_GRAPH_LEDGER_ENABLED") == "1":
        from src.analysis.adapters.graph.n4_governed_bridge import (
            N4RunIncomplete,
            run_governed_n4_in_graph,
        )
        try:
            update = await run_governed_n4_in_graph(state)
            cast(dict[str, Any], state).update(update)
            coverage = update.get("n4_coverage")
            node_result: NodeResult[object]
            if isinstance(coverage, dict) and coverage.get("status") == "COMPLETE_WITH_GAPS":
                # Reviewable partial: usable, degraded, never auto-approved.
                state["human_approval_required"] = True
                state["confidence_score"] = None
                node_result = NodeResult[object](
                    node="risk_extractor",
                    status=NodeStatus.DEGRADED,
                    degradation_reason="n4_complete_with_gaps",
                    data={
                        "coverage_gaps": list(coverage.get("gaps") or []),
                        "run_id": coverage.get("run_id"),
                    },
                )
            else:
                node_result = NodeResult[object](
                    node="risk_extractor",
                    status=(
                        NodeStatus.OK if update["extracted_risks"]
                        else NodeStatus.DEGRADED
                    ),
                    degradation_reason=(
                        None if update["extracted_risks"]
                        else "zero_findings_unassessed"
                    ),
                )
            state["node_results"] = [*state.get("node_results", []), node_result]
            _append_risk_extraction_summary(state)
            return state
        except Exception as exc:  # noqa: BLE001
            # Missing contractual AI budget is an operator action, NOT a
            # retryable transient failure or a reason to fabricate zero risks.
            if isinstance(exc, N4RunIncomplete):
                # A new failed generation may have no findings. Never promote
                # it over a previously pinned run with durable evidence.
                if exc.persisted_result_windows > 0:
                    state["n4_incremental_run_id"] = str(exc.run_id)
                    state["n4_incremental_source_sha256"] = exc.source_sha256
                    state["n4_incremental_window_coverage"] = {
                        "examined": exc.examined_windows,
                        "persisted_results": exc.persisted_result_windows,
                        "blocked_results": exc.blocked_result_windows,
                        "total": exc.total_windows,
                    }
                state["analysis_blocker_code"] = (
                    "N4_PRIOR_RUN_RECONCILIATION_REQUIRED"
                    if exc.stopped_reason == "N4PriorRunReconciliationRequired"
                    else "N4_PARTIAL_RESULTS"
                    if exc.persisted_result_windows > 0
                    else "N4_BUDGET_NOT_CONFIGURED"
                    if exc.stopped_reason == "N4BudgetNotConfigured"
                    else "N4_BUDGET_EXCEEDED"
                    if exc.stopped_reason == "N4BudgetExceeded"
                    else "DOCUMENT_AI_EGRESS_BLOCKED"
                    if exc.stopped_reason == "EgressBlocked"
                    else None
                )
            else:
                state["analysis_blocker_code"] = (
                    "DOCUMENT_AI_EGRESS_BLOCKED" if isinstance(exc, EgressBlocked)
                    else "N4_BUDGET_NOT_CONFIGURED" if "N4BudgetNotConfigured" in str(exc)
                    else "N4_BUDGET_EXCEEDED" if "N4BudgetExceeded" in str(exc)
                    else None
                )
            # No fallback to the old unbudgeted, potentially truncated tool:
            # even an unavailable provider/budget is a material failed node.
            failed = _failed_node_result("risk_extractor", exc)
            await _maybe_await(_persist_node_error(state, failed))
            _mark_risk_extraction_honest_failure(
                state,
                reason="N4 governed source-window analysis unavailable or incomplete",
                exc=exc,
            )
            state["node_results"] = [*state.get("node_results", []), failed]
            _append_risk_extraction_summary(state)
            return state
    if os.getenv("C2PRO_AI_MOCK", "0") == "1":
        # Explicit test-only seams exercise the real asynchronous pipeline and
        # source-citation checks without claiming model accuracy.  Each adapter
        # recognises only its committed test corpus.  Neither is available in
        # production: the runtime image excludes tests/ and every switch must
        # be set deliberately by a CI harness.
        if os.getenv("ENVIRONMENT", "").lower() == "test":
            proposals: list[dict[str, str]] = []
            if os.getenv("C2PRO_P0B_SYNTHETIC_N4_FIXTURE") == "1":
                from tests.e2e_seed.p0b_synthetic_n4 import proposed_fixture_risks

                proposals = proposed_fixture_risks(llm_document_text(state))
            elif os.getenv("C2PRO_NIGHTLY_SYNTHETIC_N4_FIXTURE") == "1":
                from tests.e2e_seed.nightly_synthetic_n4 import (
                    proposed_nightly_fixture_risks,
                )

                source_identity = state.get("n4_source_identity")
                proposals = proposed_nightly_fixture_risks(
                    llm_document_text(state),
                    document_type=state.get("doc_type"),
                    source_blob_sha256=source_identity.get("blob_hash")
                    if isinstance(source_identity, dict)
                    else None,
                )
            if proposals:
                source_text = llm_document_text(state)
                state["extracted_risks"] = [
                    _risk_contract_payload(item, source_text) for item in proposals
                ]
                state["confidence_score"] = None
                state["human_approval_required"] = True
                state["risk_extraction_outcome"] = "SYNTHETIC_CI_NOT_MODEL_ASSESSED"
                state["node_results"] = [
                    *state.get("node_results", []),
                    NodeResult(
                        node="risk_extractor",
                        status=NodeStatus.DEGRADED,
                        degradation_reason="synthetic_e2e_fixture_not_model_assessed",
                    ),
                ]
                logger.warning(
                    "ci_synthetic_n4_proposal_requires_human_review",
                    document_id=state.get("document_id"),
                    assessed_by_model=False,
                )
                _append_risk_extraction_summary(state)
                return state
        _mark_risk_extraction_honest_failure(
            state,
            reason="AI risk extraction unavailable in mock mode — no risks extracted",
        )
        _append_risk_extraction_summary(state)
        return state

    from src.core.ai.tools import get_tool

    try:
        async with bind_document_egress(state, EgressPath.N4_LEGACY):
            safe_text = llm_document_text(state)
            original_chars = len(safe_text)
            updated_state = await get_tool("risk_extraction", version="1.0")(state)
        risks = [
            _risk_contract_payload(item, safe_text)
            for item in (updated_state.get("extracted_risks") or [])
        ]
        updated_state["extracted_risks"] = risks
    # N4 must convert any tool/LLM failure into an honest empty extraction.
    except Exception as exc:  # noqa: BLE001
        if isinstance(exc, EgressBlocked):
            state["analysis_blocker_code"] = "DOCUMENT_AI_EGRESS_BLOCKED"
        node_result = _failed_node_result("risk_extractor", exc)
        await _maybe_await(_persist_node_error(state, node_result))
        _mark_risk_extraction_honest_failure(
            state,
            reason="AI risk extraction failed/empty — no risks extracted",
            exc=exc,
        )
        state["node_results"] = [*state.get("node_results", []), node_result]
        _append_risk_extraction_summary(state)
        return state

    if (
        not updated_state.get("extracted_risks")
        and updated_state.get("risk_extraction_outcome") == "NO_FINDINGS_UNASSESSED"
    ):
        # Tool and JSON parsing succeeded. No gold-set or section-level
        # coverage has certified "risk free"; review remains mandatory.
        updated_state["confidence_score"] = None
        updated_state["human_approval_required"] = True
        updated_state["critique_notes"] = (
            "N4 returned zero candidates; completeness and semantic recall "
            "are unassessed and require independent review."
        )
        updated_state["node_results"] = [
            *updated_state.get("node_results", []),
            NodeResult(
                node="risk_extractor",
                status=NodeStatus.DEGRADED,
                degradation_reason="zero_findings_unassessed",
            ),
        ]
        _append_risk_extraction_summary(updated_state)
        return updated_state

    if not updated_state.get("extracted_risks"):
        # The Tool adapter returns a FAILED ToolResult instead of raising for
        # many pre-provider errors (configuration, validation, quota, etc.).
        # The previous branch replaced its error with a generic RuntimeError
        # and never persisted an ADR-013 processing_error event.
        # Preserve ONLY a bounded exception-class identifier: no model text,
        # provider messages, source excerpts or secrets in evidence.
        allowed = {
            "ToolValidationError", "ToolExecutionError",
            "LLMPartialGenerationError", "ValidationError", "ValueError",
            "TypeError", "KeyError", "RuntimeError", "TimeoutError",
            "RateLimitError", "AuthenticationError", "APIConnectionError",
            "APIStatusError", "AnthropicError", "OpenAIError",
            "ProviderError", "ToolNotFoundError",
        }
        reported = updated_state.get("risk_extraction_error_type")
        cause = reported if reported in allowed else (
            "EmptyRiskExtractionResult" if not reported else "ToolFailure"
        )
        node_result = NodeResult(
            node="risk_extractor",
            status=NodeStatus.FAILED,
            error=ErrorRecord(
                node="risk_extractor",
                error_type=cause,
                message="N4 extraction failed or returned no risk items",
            ),
        )
        await _maybe_await(_persist_node_error(updated_state, node_result))
        _mark_risk_extraction_honest_failure(
            updated_state,
            reason="AI risk extraction failed/empty — no risks extracted",
        )
        updated_state["node_results"] = [
            *updated_state.get("node_results", []),
            node_result,
        ]
        _append_risk_extraction_summary(updated_state)
        return updated_state

    # Visibility marker so the /analyze response shows the filter ran.
    # The filter itself logs structured stats via the tool's logger.
    risks = updated_state.get("extracted_risks") or []
    updated_state["node_results"] = [
        *updated_state.get("node_results", []),
        _ok_node_result("risk_extractor", risks),
    ]
    updated_state["messages"].append(
        AIMessage(
            content=f"N4 risk_extractor: input_doc_chars={original_chars} "
            f"risks_emitted={len(updated_state.get('extracted_risks') or [])}"
        )
    )
    return updated_state


def _stamp_pre_hitl_contract_risk_evidence(state: ProjectState) -> None:
    """Check N4 risk candidates BEFORE HITL, regardless of project industry.

    N3 routes both 'contract' and 'other' documents into N4. A quote match
    proves only a verbatim span in N2's analysis projection, not an authenticated
    PDF excerpt or the correctness/materiality of the model's interpretation.
    Missing/invalid evidence remains reviewable but NEVER verified.
    """
    if state.get("doc_type") not in ("contract", "other"):
        return
    from src.analysis.domain.risk_provenance import VERIFIED

    source = llm_document_text(state)
    candidates = state.get("extracted_risks")
    items = candidates if isinstance(candidates, list) else []
    rows: list[dict[str, Any]] = []
    citations: list[dict[str, Any]] = []
    for i, risk in enumerate(items):
        if not isinstance(risk, dict):
            rows.append({
                "index": i, "title": "", "clause_ref": "",
                "found_in_analysis_text": False, "source_quote": None,
            })
            continue
        quote = risk.get("source_quote")
        allowed = risk.get("source_quote_status") in (None, VERIFIED)
        normalized, status = classify_quote(quote, source)
        found = bool(allowed and status == VERIFIED and normalized)
        title = risk.get("title") or risk.get("summary") or ""
        rows.append({
            "index": i,
            "title": str(title)[:200],
            "clause_ref": str(risk.get("clause_ref") or "")[:80],
            "found_in_analysis_text": found,
            "source_quote": normalized if found else None,
            **(
                {"page_number": risk.get("page_number"),
                 "page_verification_status": risk.get("page_verification_status")}
                if risk.get("page_verification_status") else {}
            ),
        })
        citations.append({
            "type": "risk", "item": str(title),
            "quote": normalized if found else "",
            "found_in_source": found,
        })
    passed = bool(rows and len(rows) == len(items)
                  and all(r["found_in_analysis_text"] for r in rows))
    state["risk_pre_hitl_evidence_passed"] = passed
    state["risk_pre_hitl_evidence_rows"] = rows
    state["citations"] = citations
    state["citation_validation_passed"] = passed


def _contract_risk_review_summary(state: ProjectState) -> dict[str, Any]:
    """HITL risk evidence payload for all N4-routed document types.

    Kept under the existing name for API/test compatibility. No category
    or sector has a different right to unverified citation claims.
    """
    if state.get("doc_type") not in ("contract", "other"):
        return {}
    rows = state.get("risk_pre_hitl_evidence_rows")
    entries = rows if isinstance(rows, list) else []
    verified = sum(1 for r in entries if r.get("found_in_analysis_text") is True)
    n4_extra: dict[str, Any] = {}
    if isinstance(state.get("n4_coverage"), dict):
        n4_extra["n4_coverage"] = state["n4_coverage"]
    if isinstance(state.get("n4_reference_register"), list):
        n4_extra["n4_reference_register"] = state["n4_reference_register"]
    return {
        **n4_extra,
        "risk_source_evidence": entries,
        "risk_source_evidence_total": len(entries),
        "risk_source_evidence_verified": verified,
        "risk_source_evidence_passed": bool(
            entries and verified == len(entries)
            and state.get("risk_pre_hitl_evidence_passed") is True
        ),
        "risk_evidence_scope": "N2 analysis text, not original-file attestation",
    }


def _stamp_pre_hitl_technical_wbs_evidence(state: ProjectState) -> None:
    """Validate technical-spec WBS against source text BEFORE N13 interrupt.

    N15 runs after HITL. Without this deterministic early check, the bound
    PROPOSED candidate has no citations and cannot cross its G1 trust gate.
    Only the original N2-protected document text is evaluated, never N12
    critique prose or human feedback. N15 still runs after an approved resume.
    """
    if state.get("doc_type") != "technical_spec":
        return
    from src.analysis.domain.citation_validation import CitationValidatorService

    original = state.get("anonymized_text") or state.get("document_text")
    source_text = original if isinstance(original, str) else ""
    items = state.get("extracted_wbs")
    wbs_items = items if isinstance(items, list) else []
    try:
        checked = CitationValidatorService().validate(source_text, [], wbs_items)
        state["citations"] = [
            {
                "type": citation.type,
                "item": citation.item,
                "quote": citation.quote,
                "found_in_source": citation.found_in_source,
            }
            for citation in checked.citations
        ]
        # No N5 items means no technical evidence, not a passing evaluation.
        state["citation_validation_passed"] = bool(wbs_items and checked.validation_passed)
    except Exception:
        logger.warning("pre_hitl_technical_wbs_citation_validation_failed", exc_info=True)
        state["citations"] = []
        state["citation_validation_passed"] = False


# ── N5 — WBS Extractor ──────────────────────────────────────────────────────


async def wbs_extractor_node(state: ProjectState) -> ProjectState:
    """N5 — Extract WBS items via WBSExtractionTool (AI) or deterministic rules (mock)."""
    if os.getenv("C2PRO_AI_MOCK", "0") == "1":
        wbs_items = [
            _wbs_contract_payload(item)
            for item in _wbs_rules.extract(llm_document_text(state))
        ]
        state["extracted_wbs"] = wbs_items
        _stamp_pre_hitl_technical_wbs_evidence(state)
        state["node_results"] = [
            *state.get("node_results", []),
            _ok_node_result("wbs_extractor", wbs_items),
        ]
        state["messages"].append(
            AIMessage(content=f"WBS extractor mock mode: {len(state['extracted_wbs'])} items")
        )
        return state

    from src.core.ai.tools import get_tool

    try:
        updated_state = await get_tool("wbs_extraction", version="1.0")(state)
        wbs_items = [
            _wbs_contract_payload(item)
            for item in (updated_state.get("extracted_wbs") or [])
        ]
        updated_state["extracted_wbs"] = wbs_items
        _stamp_pre_hitl_technical_wbs_evidence(updated_state)
    # N5 isolates extraction tool failures and surfaces them as NodeResult.
    except Exception as exc:  # noqa: BLE001
        node_result = _failed_node_result("wbs_extractor", exc)
        await _maybe_await(_persist_node_error(state, node_result))
        state["extracted_wbs"] = []
        _stamp_pre_hitl_technical_wbs_evidence(state)
        state["node_results"] = [*state.get("node_results", []), node_result]
        state["messages"].append(
            AIMessage(content="N5 wbs_extractor: failed (see node_results)")
        )
        return state

    wbs_items = updated_state.get("extracted_wbs") or []
    updated_state["node_results"] = [
        *updated_state.get("node_results", []),
        _ok_node_result("wbs_extractor", wbs_items),
    ]
    return updated_state


# ── N9 — Budget Parser (delegates to extended) ──────────────────────────────


async def budget_parser_node(state: ProjectState) -> ProjectState:
    """N9 — Delegates to the extended budget parser with BOM extraction."""
    from src.analysis.adapters.graph.nodes_extended import budget_parser_extended_node

    return await budget_parser_extended_node(state)


# ── N12 — Critique ──────────────────────────────────────────────────────────


async def _apply_temporal_review_gate(state: ProjectState) -> None:
    """PR-C2 trust seam: a pinned revision whose temporal identity is unresolved
    must take the canonical approval path. Only ever raises the flag; a lookup
    failure fails closed.
    """
    revision_id = state.get("document_revision_id")
    if not revision_id:
        return
    tenant_id = state.get("tenant_id")
    # Resolved through the module so the seam stays a single replaceable authority.
    from src.temporal.adapters import temporal_review_gate

    try:
        if not tenant_id:
            raise ValueError("a pinned revision without a tenant cannot be checked")
        decision = await temporal_review_gate.revision_requires_temporal_review(
            tenant_id=tenant_id,
            document_id=state["document_id"],
            revision_id=revision_id,
        )
        required, reason, detail = decision.required, decision.reason, decision.detail
    except Exception as exc:  # noqa: BLE001 - fail closed on any lookup failure
        logger.warning("temporal_review_lookup_failed", revision_id=revision_id, error=str(exc))
        required, reason, detail = True, "temporal_review_lookup_failed", None
    state["temporal_review_reason"] = reason
    if required:
        logger.info("temporal_review_required", revision_id=revision_id, reason=reason, detail=detail)
        state["human_approval_required"] = True


async def critique_node(
    state: ProjectState, config: RunnableConfig = None  # type: ignore[assignment]
) -> ProjectState:
    """N12 — critique; optional budgeted calls require a verified checkpoint."""
    # N15's general branch executes after HITL; certify source spans before
    # routing an analysis candidate to N13, without invoking any more AI.
    _stamp_pre_hitl_contract_risk_evidence(state)
    if os.getenv("C2PRO_AI_MOCK", "0") == "1":
        # Mock output is not a measured assessment and must not bypass HITL.
        state["confidence_score"] = None
        state["retry_count"] = 0
        state["critique_notes"] = "Mock critique: not assessed; human review required."
        state["human_approval_required"] = True
        await _apply_temporal_review_gate(state)
        if state.get("doc_type") == "technical_spec" and state.get("citation_validation_passed") is not True:
            state["human_approval_required"] = True
        state["node_results"] = [
            *state.get("node_results", []),
            _ok_node_result(
                "critique",
                {
                    "confidence": state["confidence_score"],
                    "retry_count": state["retry_count"],
                    "human_approval_required": state["human_approval_required"],
                },
                confidence=state["confidence_score"],
            ),
        ]
        state["messages"].append(AIMessage(content="Critique mock mode: not assessed; human review required."))
        return state

    if os.getenv("C2PRO_N12_MODE", "").strip().lower() == "off":
        # Explicit operator bypass of the N12 LLM: no model call, no assessed
        # confidence, and the human gate is always required.
        state["confidence_score"] = None
        state["retry_count"] = 0
        state["critique_notes"] = "N12 critique disabled (C2PRO_N12_MODE=off): not assessed; human review required."
        state["human_approval_required"] = True
        await _apply_temporal_review_gate(state)
        state["human_approval_required"] = True
        state["node_results"] = [
            *state.get("node_results", []),
            _ok_node_result(
                "critique",
                {
                    "confidence": None,
                    "retry_count": 0,
                    "human_approval_required": True,
                    "mode": "off",
                },
                confidence=None,
            ),
        ]
        state["messages"].append(AIMessage(content="Critique off: not assessed; human review required."))
        return state

    source_text = llm_document_text(state)
    # N2 can redact or replace source text. An attestation of the *original*
    # does not certify a transformed projection, even with a matching revision.
    source_complete = is_n12_source_attestation_valid(
        state, source_text=source_text,
    )
    try:
        service: AIExtractionPort = get_ai_service(state.get("tenant_id"))
        if os.getenv("C2PRO_N12_CHECKPOINT_ESCROW") == "1":
            from src.analysis.adapters.ai.n12_checkpoint_escrow_port import (
                N12CheckpointIdentityError,
                N12GovernedExtraction,
                bind_n12_checkpoint_escrow,
            )
            from src.analysis.adapters.graph.n12_checkpoint_witness import (
                verify_n12_durable_predecessor,
            )

            # Never pass checkpoint_persisted=True without an authenticated
            # PostgreSQL predecessor snapshot for this *exact* node input.
            await verify_n12_durable_predecessor(
                state=state, model_safe_source=source_text, config=config,
            )
            if not callable(getattr(service, "run_full_source_review", None)):
                raise N12CheckpointIdentityError("N12_SERVICE_GOVERNED_REVIEW_MISSING")
            service = bind_n12_checkpoint_escrow(
                state=state,
                model_safe_source=source_text,
                service=cast(N12GovernedExtraction, service),
                checkpoint_persisted=True,
            )
        use_case = CritiqueExtractionUseCase(ai=service)
        result = await use_case.execute(
            CritiqueExtractionCommand(
                extracted_risks=state["extracted_risks"],
                extracted_wbs=state["extracted_wbs"],
                doc_type=state.get("doc_type"),
                retry_count=state["retry_count"],
                # Reuse the same document already held by this graph; prefer
                # its PII-protected form. No additional document or tenant read.
                source_text=source_text or None,
                source_complete=source_complete,
            )
        )
    # N12 isolates critique service failures and routes to HITL for review.
    except Exception as exc:  # noqa: BLE001
        # An earlier attempt cannot supply confidence after critique fails.
        state["confidence_score"] = None
        node_result = _failed_node_result("critique", exc)
        await _maybe_await(_persist_node_error(state, node_result))
        state["human_approval_required"] = True
        state["node_results"] = [*state.get("node_results", []), node_result]
        state["messages"].append(AIMessage(content="N12 critique: failed (see node_results)"))
        return state

    state["confidence_score"] = result.confidence
    state["retry_count"] = result.retry_count
    state["critique_notes"] = result.critique_notes
    state["human_approval_required"] = result.human_approval_required
    if state.get("risk_extraction_outcome") == "NO_FINDINGS_UNASSESSED":
        # Zero candidates can be a valid JSON parse but still lack proof of
        # source completeness, so never let a high N12 score bypass review.
        state["confidence_score"] = None
        state["retry_count"] = 0
        state["human_approval_required"] = True
        state["critique_notes"] = (
            "N4 zero findings remain unassessed: independent coverage/recall "
            "has not been established."
        )
    if (
        state.get("doc_type") in ("contract", "other")
        and state.get("risk_pre_hitl_evidence_passed") is not True
    ):
        state["human_approval_required"] = True
        state["confidence_score"] = None
        state["retry_count"] = 0
        warning = (
            "N4 risk source evidence incomplete or unverified; "
            "review required before accepting this candidate."
        )
        # Preserve N12's original evidence-based clause references.
        existing_notes = state.get("critique_notes") or ""
        state["critique_notes"] = (
            f"{existing_notes}\n{warning}" if existing_notes else warning
        )
    await _apply_temporal_review_gate(state)
    if state.get("doc_type") == "technical_spec" and state.get("citation_validation_passed") is not True:
        # An N12 confidence estimate never substitutes for N5 source evidence.
        state["human_approval_required"] = True
    state["node_results"] = [
        *state.get("node_results", []),
        _ok_node_result(
            "critique",
            {
                "status": result.status,
                "confidence": result.confidence,
                "retry_count": result.retry_count,
                "human_approval_required": state["human_approval_required"],
            },
            confidence=result.confidence,
        ),
    ]
    confidence_label = (
        "not assessed" if result.confidence is None else f"{result.confidence:.2f}"
    )
    state["messages"].append(
        AIMessage(
            content=(
                f"Critique status={result.status} confidence={confidence_label} "
                f"retry_count={result.retry_count}"
            )
        )
    )
    return state


# ── N13 — Human Interrupt (HITL) ────────────────────────────────────────────

HUMAN_DECISION_APPROVE = "approve"
HUMAN_DECISION_REJECT = "reject"


def _parse_resume_provenance(payload: Any) -> dict[str, str]:
    """Attempt provenance supplied by the resuming caller, if any."""
    if isinstance(payload, dict):
        provenance = payload.get("resume_provenance")
        if isinstance(provenance, dict):
            return {str(k): str(v) for k, v in provenance.items()}
    return {}


def _parse_human_decision(payload: Any) -> tuple[str | None, str]:
    """Normalise whatever Command(resume=...) supplied into (decision, feedback).

    Accepts the structured dict this codebase sends
    ({"decision": "approve"|"reject", "feedback": str}) and a bare string,
    so a resume issued by an operator or an older caller still routes
    deterministically. Anything unrecognised yields (None, "") and the node
    fails closed.
    """
    if isinstance(payload, dict):
        raw_decision = payload.get("decision")
        feedback = payload.get("feedback") or ""
    else:
        raw_decision = payload
        feedback = ""

    decision = str(raw_decision).strip().lower() if raw_decision is not None else ""
    if decision in {HUMAN_DECISION_APPROVE, HUMAN_DECISION_REJECT}:
        return decision, str(feedback)
    return None, str(feedback)


def route_after_human_interrupt(state: ProjectState) -> str:
    """Conditional edge out of N13.

    Only an explicit approval continues into the enrichment fan-out. A
    rejection (or any state still awaiting a human) terminates instead --
    previously this was an unconditional edge, so a rejected or
    still-pending run fell through into enrichment and, ultimately, N17.
    """
    if state.get("workflow_terminated"):
        return "terminated"
    if state.get("human_approval_required"):
        return "terminated"
    if state.get("human_decision") == HUMAN_DECISION_REJECT:
        return "terminated"
    return "enrichment_dispatch"


async def _claim_checkpoint_lineage_for_current_attempt(state: ProjectState) -> None:
    """N13 defense-in-depth: re-assert the lineage claim from graph state.

    #758. The authoritative claim happens BEFORE the graph starts (see
    ``_run_analysis_graph_best_effort``); this one is idempotent and covers a
    review that only became active during the run.
    """
    await claim_review_lineage_for_current_attempt(
        thread_id=state.get("thread_id"),
        tenant_id=state.get("tenant_id"),
        document_id=state.get("document_id"),
    )


def _technical_wbs_review_summary(state: ProjectState) -> dict[str, Any]:
    """Reviewer-visible source evidence, without promoting model claims.

    Only quotes already matched exactly to the N2-protected analysis text
    are labeled verified-in-text. Missing or invented quotes remain explicitly
    unverified; this is NOT a cryptographic source-file attestation.
    """
    if state.get("doc_type") != "technical_spec":
        return {}
    items = state.get("extracted_wbs")
    proposed = items if isinstance(items, list) else []
    all_citations = state.get("citations")
    citations = all_citations if isinstance(all_citations, list) else []
    rows: list[dict[str, Any]] = []
    for item in proposed:
        if not isinstance(item, dict):
            continue
        code = item.get("code")
        name = item.get("name")
        quote = item.get("source_quote")
        if not isinstance(code, str):
            continue
        valid = [
            c for c in citations
            if isinstance(c, dict) and c.get("type") == "wbs"
            and c.get("item") == code and c.get("quote") == quote
            and c.get("found_in_source") is True
        ]
        verified = bool(isinstance(quote, str) and quote.strip() and len(valid) == 1)
        rows.append({
            "code": code,
            "name": name if isinstance(name, str) else "",
            "found_in_analysis_text": verified,
            # No invented quotation may be shown as source evidence.
            "source_quote": quote if verified else None,
        })
    verified_count = sum(1 for item in rows if item["found_in_analysis_text"])
    return {
        "wbs_source_evidence": rows,
        "wbs_source_evidence_verified": verified_count,
        "wbs_source_evidence_total": len(rows),
        "wbs_source_evidence_passed": bool(
            rows and verified_count == len(rows)
            and state.get("citation_validation_passed") is True
        ),
    }


def _n4_coverage_review_metadata(state: ProjectState) -> dict[str, Any]:
    """Bind exact N4 coverage to the HITL review's durable metadata."""
    coverage = state.get("n4_coverage")
    if isinstance(coverage, dict):
        return {"analysis_n4_coverage": dict(coverage)}
    return {}


async def human_interrupt_node(state: ProjectState) -> ProjectState:
    """N13 — Route through HITL service and raise LangGraph Interrupt.

    Delegates domain routing to HumanInTheLoopService; interrupt stays here.
    """
    from src.modules.hitl.domain.entities import ImpactLevel, ReviewStatus

    tenant_id = state.get("tenant_id")
    if tenant_id:
        try:
            # Reaching N13 with an explicit human-approval requirement is
            # itself a hard review boundary. Confidence must never downgrade
            # that requirement back into an automatic approval. This happens
            # legitimately when critique retries are exhausted even if the
            # extractor's aggregate confidence remains high (#792).
            assessed_confidence = state.get("confidence_score")
            impact = (
                ImpactLevel.HIGH
                if (
                    bool(state.get("human_approval_required"))
                    or assessed_confidence is None
                    or assessed_confidence < 0.5
                )
                else ImpactLevel.MEDIUM
            )
            async with get_session_with_tenant(UUID(tenant_id)) as session:
                # #711: a stale processing worker must not route a review.
                await fence_current(session)
                service = get_hitl_service_for_graph(
                    session=session, tenant_id=UUID(tenant_id),
                )
                metadata: dict[str, Any] = {
                    "tenant_id": tenant_id,
                    "project_id": state["project_id"],
                    "document_id": state["document_id"],
                    "review_type": "analysis_critique",
                    # C2PRO #714: no decision until the exact candidate is
                    # persisted and bound (see document_artifact_completion).
                    "trust_candidate_required": True,
                    **_n4_coverage_review_metadata(state),
                }
                thread_id = state.get("thread_id")
                if thread_id:
                    metadata["thread_id"] = thread_id
                # C2PRO #714: when the exact candidate envelope is already
                # known, bind it to the review at creation. Never trusted
                # blindly: approval re-verifies id+version+digest in the DB.
                candidate_binding = state.get("candidate_binding")
                if isinstance(candidate_binding, dict):
                    metadata["candidate_binding"] = dict(candidate_binding)

                # C2PRO P0b HITL review UX hotfix: a reviewer deciding
                # Approve/Reject needs more than a bare item_id -- these
                # fields are all derived from data this node already has
                # (never fabricated) so the review queue can render a real
                # decision title, reason, and outcome explanation instead of
                # raw technical metadata. See ReviewItemCard.tsx.
                doc_type = state.get("doc_type") or "unknown"
                reason = (
                    "This document was flagged as high impact and requires "
                    "human review before the analysis can complete."
                    if impact == ImpactLevel.HIGH
                    else "This analysis requires human confirmation before it can complete."
                )
                # Derive navigation only from structured N4 risk clause_ref
                # codes that match immutable rows physically bound to this
                # tenant/project/document/revision. N12 critique prose has NO
                # authoritative clause IDs; never synthesize links from it.
                source_references: list[dict[str, str]] = []
                risk_codes = review_risk_clause_codes(state.get("extracted_risks"))
                revision_id = state.get("document_revision_id")
                if risk_codes and revision_id:
                    try:
                        pinned_revision = UUID(revision_id)
                        pinned_document = UUID(state["document_id"])
                        pinned_project = UUID(state["project_id"])
                        repo = SqlAlchemyDocumentRepository(session)
                        persisted = await repo.list_clauses_bound_to_revision(
                            UUID(tenant_id), pinned_document, pinned_revision
                        )
                        source_references = grounded_review_source_references(
                            tenant_id=UUID(tenant_id),
                            project_id=pinned_project,
                            document_id=pinned_document,
                            revision_id=pinned_revision,
                            clause_codes=risk_codes,
                            persisted_clauses=persisted,
                        )
                    except Exception as exc:  # noqa: BLE001
                        # A lookup error must not upgrade a risky critique to
                        # evidence; review still proceeds with document fallback.
                        logger.warning(
                            "hitl_source_reference_unavailable",
                            reason=type(exc).__name__,
                            document_id=state.get("document_id"),
                        )
                review_status = await service.route_for_review(
                    item_id=UUID(state["document_id"]),
                    item_type=doc_type,
                    # Database column is NOT NULL; sentinel zero is not assessed confidence.
                    confidence=(assessed_confidence if assessed_confidence is not None else 0.0),
                    impact_level=impact,
                    item_data={
                        "project_id": state["project_id"],
                        "document_id": state["document_id"],
                        "doc_type": doc_type,
                        "document_filename": state.get("document_filename"),
                        "retry_count": state.get("retry_count", 0),
                        "confidence_assessed": assessed_confidence is not None,
                        "critique_notes": state.get("critique_notes", ""),
                        "source_references": source_references,
                        **_technical_wbs_review_summary(state),
                        **_contract_risk_review_summary(state),
                        "thread_id": state.get("thread_id"),
                        **(
                            {"candidate_binding": dict(candidate_binding)}
                            if isinstance(candidate_binding, dict)
                            else {}
                        ),
                        "reason": reason,
                        "approve_meaning": (
                            "Continue the analysis using this reviewed result. "
                            "The document will be marked ANALYZED once processing completes."
                        ),
                        "reject_meaning": (
                            "Reject this result. The document will require correction "
                            "or re-analysis before it can be marked ANALYZED."
                        ),
                    },
                    metadata=metadata,
                )
                if review_status == ReviewStatus.APPROVED:
                    state["human_approval_required"] = False
                    state["messages"].append(
                        AIMessage(content="HITL auto-approved; continuing analysis.")
                    )
                    return state
        # HITL routing must fail open to LangGraph interrupt instead of approving.
        except Exception as exc:  # noqa: BLE001
            import structlog

            state["node_results"] = [
                *state.get("node_results", []),
                NodeResult(
                    node="human_interrupt",
                    status=NodeStatus.DEGRADED,
                    degradation_reason="hitl_routing_failed",
                ),
            ]
            structlog.get_logger().warning(
                "hitl_routing_failed_falling_back_to_interrupt",
                document_id=state.get("document_id"),
                error_type=type(exc).__name__,
                exc_info=True,
            )

    # #758: take the review's checkpoint LINEAGE over before the interrupt
    # becomes actionable.
    #
    # route_for_review deduplicates on the document, so a takeover adopts the
    # review its predecessor created -- still carrying the SUPERSEDED thread
    # and checkpoint. Binding the real checkpoint id afterwards is
    # best-effort, so if it fails the only active review stays resumable
    # through the dead attempt's lineage, and a later HITL approval runs
    # outside processing authority where #711 can no longer repair it.
    #
    # Claiming the thread HERE, before interrupt() raises, is what keeps
    # checkpoint-id capture safely best-effort: the thread alone is enough,
    # because an authority-scoped thread holds exactly one attempt's
    # checkpoints, so a thread-only restore is necessarily this attempt's.
    await _claim_checkpoint_lineage_for_current_attempt(state)

    # C2PRO P0b true-resume hotfix: interrupt() does NOT return on the first
    # execution -- it raises GraphInterrupt and LangGraph persists the
    # interrupted checkpoint. Everything below therefore runs ONLY on a
    # resume, where interrupt() returns the value supplied by
    # Command(resume=...). The previous code discarded that return value, so
    # a resumed run could not know what the human decided and unconditionally
    # re-set human_approval_required=True -- which, combined with an
    # unconditional edge onward, made approval and rejection
    # indistinguishable downstream.
    #
    # NOTE: a resumed node re-executes FROM THE TOP, so the routing block
    # above runs again on every resume (verified empirically against
    # langgraph 1.2.10). That is safe only because route_for_review() is
    # idempotent for an already-active review (its find_active_review
    # guard) -- do not add non-idempotent side effects before this call.
    decision_payload = interrupt(
        {
            "reason": "approval_required",
            "project_id": state["project_id"],
            "document_id": state["document_id"],
            "doc_type": state["doc_type"],
            "retry_count": state["retry_count"],
        }
    )

    decision, feedback = _parse_human_decision(decision_payload)
    provenance = _parse_resume_provenance(decision_payload)
    if provenance:
        state["resume_provenance"] = provenance
    state["human_decision"] = decision or ""
    if feedback:
        state["human_feedback"] = feedback

    if decision == HUMAN_DECISION_REJECT:
        state["human_approval_required"] = False
        state["workflow_terminated"] = True
        state["termination_reason"] = feedback or "Rejected by human reviewer."
        state["messages"].append(AIMessage(content="Human rejected the analysis; terminating."))
        return state

    if decision == HUMAN_DECISION_APPROVE:
        state["human_approval_required"] = False
        state["messages"].append(AIMessage(content="Human approved; continuing analysis."))
        return state

    # Resumed without a decision this node understands. Fail closed: stay
    # pending rather than silently proceeding to persist an unapproved
    # analysis.
    state["human_approval_required"] = True
    state["messages"].append(
        AIMessage(content="Resumed without a recognised human decision; still pending.")
    )
    return state


# ── N17 — Save to DB ────────────────────────────────────────────────────────


async def _save_to_db_fenced(state: ProjectState, provenance: Any) -> ProjectState:
    """N17 for a fenced resume: one atomic transaction, ownership verified.

    Emits ``analysis.persisted`` (inside that transaction), never
    ``graph.completed`` -- the graph continues after N17, so those are
    different facts. ``graph.completed`` is recorded later, only against a
    verified terminal checkpoint.
    """
    from src.analysis.application.persist_resume_analysis import (
        persist_resume_analysis_atomically,
    )
    from src.modules.hitl.adapters.persistence.resume_ownership import OwnershipError

    try:
        result = await persist_resume_analysis_atomically(
            state=dict(state), provenance=provenance
        )
    except OwnershipError as exc:
        # Fenced out: a newer attempt owns this operation, or the lease
        # lapsed. This worker may keep computing, but it must not persist.
        # Surfaced as a node failure so nothing downstream reads it as done.
        node_result = _failed_node_result("save_to_db", exc)
        state["node_results"] = [*state.get("node_results", []), node_result]
        state["messages"].append(
            AIMessage(content=f"N17 save_to_db: fenced out, no writes performed ({exc})")
        )
        logger.warning(
            "hitl_resume_n17_fenced_out",
            document_id=state.get("document_id"),
            error=str(exc),
        )
        return state
    except Exception as exc:  # noqa: BLE001 - reported, never silently swallowed
        node_result = _failed_node_result("save_to_db", exc)
        await _maybe_await(_persist_node_error(state, node_result))
        state["node_results"] = [*state.get("node_results", []), node_result]
        state["messages"].append(AIMessage(content="N17 save_to_db: failed (see node_results)"))
        return state

    state["analysis_id"] = str(result.analysis_id)
    state["node_results"] = [
        *state.get("node_results", []),
        _ok_node_result(
            "save_to_db",
            {"analysis_id": str(result.analysis_id), "created": result.created},
        ),
    ]
    state["messages"].append(
        AIMessage(
            content=(
                f"Persisted analysis {result.analysis_id}."
                if result.created
                else f"Analysis {result.analysis_id} already durable for this operation."
            )
        )
    )
    return state


async def save_to_db_node(state: ProjectState) -> ProjectState:
    """N17 — Persist analysis and alerts via PersistAnalysisUseCase (WBS stays a proposal, #830)."""
    from src.analysis.domain.selective_review import applies

    if applies(state) or state.get("selective_review_completed") is True:
        # A stale/pre-B1 checkpoint must never promote all findings through N17.
        raise RuntimeError("SELECTIVE_REVIEW_REQUIRES_PROVISIONAL_COMPLETION")
    if not state.get("tenant_id"):
        state["messages"].append(AIMessage(content="Missing tenant_id; skipping persistence."))
        return state

    # A post-HITL N15 failure or missing citation result cannot produce
    # canonical TRUSTED state. The human decision remains an audited fact,
    # not authorization to persist unsupported source claims.
    if (
        state.get("doc_type") == "technical_spec"
        and state.get("citation_validation_passed") is not True
    ):
        logger.warning("n17_technical_wbs_source_validation_not_passed", document_id=state.get("document_id"))
        state["node_results"] = [
            *state.get("node_results", []),
            NodeResult(
                node="save_to_db",
                status=NodeStatus.SKIPPED,
                degradation_reason="technical_wbs_source_validation_required",
            ),
        ]
        state["messages"].append(
            AIMessage(content="N17 save_to_db: skipped -- technical source citations are not validated.")
        )
        return state

    # Lane C / C3a: canonical state (analysis row, risk alerts, canonical WBS,
    # graph.completed) is written only by a run that needs no human approval or
    # that a human approved (N13 sets the flag to False). A run that reached N17
    # with approval still required -- C2PRO_SKIP_HITL / C2PRO_AI_MOCK route past
    # N13 -- is exactly the run whose #714 artifact is persisted PROPOSED
    # (document_artifact_completion._requires_human_approval): it must not mutate
    # what the trusted revision established. Same fail-closed rule: anything but
    # an explicit False is untrusted.
    if state.get("human_approval_required") is not False:
        logger.info(
            "n17_canonical_write_skipped_untrusted",
            document_id=state.get("document_id"),
            revision_id=state.get("document_revision_id"),
        )
        state["node_results"] = [
            *state.get("node_results", []),
            NodeResult(
                node="save_to_db",
                status=NodeStatus.SKIPPED,
                degradation_reason="canonical_write_requires_trusted_approval",
            ),
        ]
        state["messages"].append(
            AIMessage(
                content="N17 save_to_db: skipped -- human approval is still required, "
                "so no canonical state is written."
            )
        )
        return state

    # C2PRO P0b crash-safe resume V3: a fenced resume persists through ONE
    # atomic transaction that also re-verifies this attempt still owns the
    # operation. The legacy path below stays for non-resume runs, which have
    # no operation to fence against.
    from src.analysis.application.persist_resume_analysis import (
        ResumeProvenance,
    )

    provenance = ResumeProvenance.from_state(dict(state))
    if provenance is not None:
        return await _save_to_db_fenced(state, provenance)

    from src.analysis.adapters.persistence.analysis_repository import SqlAlchemyAnalysisRepository
    from src.analysis.application.persist_analysis_use_case import (
        PersistAnalysisCommand,
        PersistAnalysisUseCase,
    )
    from src.analysis.domain.report_assembly import decision_snapshot_for_persistence

    tenant_id = UUID(state["tenant_id"])
    try:
        async with get_session_with_tenant(tenant_id) as session:
            # #711: analysis and alerts commit only for the current processing
            # owner (same transaction as the writes). #830: the extracted WBS is
            # kept as a proposal in the analysis; canonical WBS is never written.
            await fence_current(session)
            risks = await _bind_risk_alert_sources(
                session=session,
                tenant_id=tenant_id,
                project_id=UUID(state["project_id"]),
                document_id=state.get("document_id"),
                revision_id=state.get("document_revision_id"),
                risks=state.get("extracted_risks", []),
            )
            result = await PersistAnalysisUseCase(
                analysis_repo=SqlAlchemyAnalysisRepository(session),
            ).execute(
                PersistAnalysisCommand(
                    project_id=UUID(state["project_id"]),
                    tenant_id=tenant_id,
                    extracted_risks=risks,
                    extracted_wbs=state.get("extracted_wbs", []),
                    coherence_score=state.get("coherence_score", 0),
                    coherence_breakdown=state.get("coherence_breakdown", {}),
                    single_document_assessment=state.get("single_document_assessment"),
                    decision_snapshot=decision_snapshot_for_persistence(
                        state.get("decision_package"),
                        document_id=state.get("document_id"),
                        revision_id=state.get("document_revision_id"),
                    ),
                )
            )
    # N17 persists best-effort and reports persistence failures as NodeResult.
    except Exception as exc:  # noqa: BLE001
        node_result = _failed_node_result("save_to_db", exc)
        await _maybe_await(_persist_node_error(state, node_result))
        state["node_results"] = [*state.get("node_results", []), node_result]
        state["messages"].append(AIMessage(content="N17 save_to_db: failed (see node_results)"))
        return state

    state["analysis_id"] = str(result.analysis_id)
    try:
        await record_project_event_and_enqueue_snapshot(
            project_id=UUID(state["project_id"]),
            tenant_id=tenant_id,
            event_type="graph.completed",
            payload={
                "analysis_id": str(result.analysis_id),
                "document_id": state["document_id"],
            },
            trigger=SnapshotTrigger.GRAPH_COMPLETED,
            actor="analysis_graph",
        )
    except Exception:  # noqa: BLE001 - temporal observability must not fail analysis persistence.
        logger.warning(
            "graph_completed_snapshot_trigger_failed",
            project_id=state.get("project_id"),
            tenant_id=state.get("tenant_id"),
            exc_info=True,
        )
    state["node_results"] = [
        *state.get("node_results", []),
        _ok_node_result("save_to_db", {"analysis_id": str(result.analysis_id)}),
    ]
    state["messages"].append(AIMessage(content=f"Persisted analysis {result.analysis_id}."))
    return state


async def _bind_risk_alert_sources(
    *,
    session: Any,
    tenant_id: UUID,
    project_id: UUID,
    document_id: object,
    revision_id: object,
    risks: object,
) -> list[dict[str, Any]]:
    """Carry only exact, tenant-scoped source clauses into RISK alert payloads."""
    raw_risks = risks if isinstance(risks, list) else []
    try:
        document = UUID(str(document_id))
        revision = UUID(str(revision_id))
    except (TypeError, ValueError):
        return bind_risk_alert_source_references(raw_risks, [])

    try:
        persisted = await SqlAlchemyDocumentRepository(session).list_clauses_bound_to_revision(
            tenant_id, document, revision
        )
        refs = grounded_review_source_references(
            tenant_id=tenant_id,
            project_id=project_id,
            document_id=document,
            revision_id=revision,
            clause_codes=review_risk_clause_codes(raw_risks),
            persisted_clauses=persisted,
        )
    except Exception as exc:  # noqa: BLE001 - a source lookup cannot fabricate or block the risk alert.
        logger.warning(
            "risk_alert_source_reference_unavailable",
            reason=type(exc).__name__,
            document_id=str(document),
        )
        refs = []
    return bind_risk_alert_source_references(raw_risks, refs)
