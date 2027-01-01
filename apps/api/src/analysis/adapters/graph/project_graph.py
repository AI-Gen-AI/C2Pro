"""Serial ProjectGraph skeleton for ADR-017 Tier-2.

TS-UT-ADR017-PG-001
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from difflib import SequenceMatcher
from time import perf_counter
from typing import Any
from uuid import UUID, uuid4

import structlog
from langchain_core.runnables import RunnableLambda
from langgraph.graph import END, StateGraph
from langgraph.graph.state import CompiledStateGraph

from src.analysis.adapters.graph.project_coherence_result import ProjectCoherenceResult
from src.analysis.adapters.graph.project_graph_state import (
    CoherenceAlertEvidence,
    ProjectGraphState,
)
from src.analysis.adapters.graph.review_source_references import risk_quote_source_key
from src.analysis.adapters.graph.risk_signal_bridge import RiskBridgeResult, build_risk_signals
from src.analysis.adapters.graph.structured_source_comparison import compare_original_source_rows
from src.analysis.domain.contracts import (
    BudgetItem,
    Citation,
    CoherenceFinding,
    DocumentArtifact,
    RiskItem,
    WbsActivity,
)
from src.analysis.domain.contracts import (
    Severity as ArtifactSeverity,
)
from src.analysis.domain.documentation_health import DocumentationHealthSignal
from src.analysis.domain.node_result import ErrorRecord, NodeResult, NodeStatus
from src.change_intelligence.application.change_impact_report import build_change_impact_report
from src.change_intelligence.domain.contracts import ChangeSet, ObjectType, SemanticChange
from src.coherence.graph.graph import evaluate_coherence_async
from src.coherence.graph.state import EvaluationConfig
from src.coherence.models import (
    CoherenceCategory as FindingCategory,
)
from src.coherence.models import (
    EnrichedCoherenceResult,
    FindingSignal,
    SeverityLevel,
)
from src.health.application.b10_scoring import snapshot_cutoff
from src.health.application.coherence_subscore import coherence_subscore_from_result
from src.health.application.contract_scorer import score_contract_dimension
from src.health.application.documentation_scorer import score_documentation_dimension
from src.health.application.governance_scorer import score_governance_dimension
from src.health.application.health_engine import assemble_health_vector
from src.health.application.risk_scorer import score_risk_dimension
from src.project_state.domain.coverage_binding import resolve_coverage
from src.project_state.domain.entities import ProjectRisk

logger = structlog.get_logger(__name__)

PROJECT_GRAPH_NODE_ORDER = [
    "load_current_artifacts",
    "align_entities",
    "cross_doc_coherence",
    "change_impact",
    "health",
    "snapshot_delta",
    "write_snapshot",
    "alert_correlation",
    "hitl_routing",
]


def _ok(node: str, data: object = None) -> list[NodeResult[object]]:
    return [NodeResult(node=node, status=NodeStatus.OK, data=data)]


def _skipped(node: str, reason: str) -> list[NodeResult[object]]:
    return [NodeResult(node=node, status=NodeStatus.SKIPPED, degradation_reason=reason)]


def _degraded(node: str, reason: str) -> list[NodeResult[object]]:
    return [NodeResult(node=node, status=NodeStatus.DEGRADED, degradation_reason=reason)]


def _failed(node: str, exc: Exception) -> list[NodeResult[object]]:
    return [
        NodeResult(
            node=node,
            status=NodeStatus.FAILED,
            error=ErrorRecord(
                node=node,
                error_type=type(exc).__name__,
                message=str(exc),
            ),
        )
    ]


def _artifact_key(artifact: DocumentArtifact) -> str:
    return artifact.document_revision_id or artifact.document_id


def load_current_artifacts(state: ProjectGraphState) -> dict[str, object]:
    artifacts = state.get("artifacts", [])
    source_refs = state.get("structured_source_refs", [])
    # Source-only XLSX observations are not approved baselines or extra trusted
    # document-analysis artifacts, and are not yet included in scoring.
    details: dict[str, object] = {"artifact_count": len(artifacts)}
    if source_refs:
        details["structured_source_revision_count"] = len(source_refs)
        details["structured_source_role"] = "source_evidence_only_not_projected"
    return {
        "artifacts": artifacts,
        "structured_source_refs": source_refs,
        "node_results": _ok("load_current_artifacts", details),
    }


def align_entities(state: ProjectGraphState) -> dict[str, object]:
    anchors_by_doc_type: dict[str, list[str]] = {}
    for artifact in state.get("artifacts", []):
        anchors_by_doc_type.setdefault(artifact.doc_type, []).append(_artifact_key(artifact))
    details: dict[str, object] = {"doc_type_groups": anchors_by_doc_type}
    source_groups: dict[str, list[str]] = {}
    for source in state.get("structured_source_refs", []):
        family = str(source.get("family") or "")
        document_id = str(source.get("document_id") or "")
        revision_id = str(source.get("revision_id") or "")
        if family in {"budget", "schedule"} and document_id and revision_id:
            source_groups.setdefault(family, []).append(f"{document_id}@{revision_id}")
    if source_groups:
        details["structured_source_revision_groups"] = source_groups
    return {"node_results": _ok("align_entities", details)}


def _coherence_category(value: str | None) -> FindingCategory | None:
    normalized = (value or "").upper().strip()
    aliases: dict[str, FindingCategory] = {
        "SCHEDULE": "TIME",
        "TIME": "TIME",
        "TECH": "TECHNICAL",
        "TECHNICAL": "TECHNICAL",
        "FINANCIAL": "BUDGET",
        "BUDGET": "BUDGET",
        "LEGAL": "LEGAL",
        "SCOPE": "SCOPE",
        "QUALITY": "QUALITY",
    }
    return aliases.get(normalized)


def _finding_severity(value: ArtifactSeverity | None) -> SeverityLevel:
    if value is ArtifactSeverity.CRITICAL:
        return "critical"
    if value is ArtifactSeverity.HIGH:
        return "high"
    if value is ArtifactSeverity.LOW:
        return "low"
    return "medium"


def _severity_to_impact(value: object) -> float:
    normalized = getattr(value, "value", value)
    return {
        "CRITICAL": 0.9,
        "HIGH": 0.7,
        "MEDIUM": 0.5,
        "LOW": 0.3,
    }.get(str(normalized).upper(), 0.3)


def _finding_signal_for_artifact(
    artifact: DocumentArtifact,
    finding_index: int,
    finding: CoherenceFinding,
) -> FindingSignal | None:
    category = _coherence_category(getattr(finding, "category", None))
    if category is None:
        return None
    score = finding.score
    impact = 1.0 - (score / 100.0) if score is not None else _severity_to_impact(finding.severity)
    return FindingSignal(
        rule_id=finding.rule_id or "ARTIFACT-COHERENCE-FINDING",
        clause_id=f"{_artifact_key(artifact)}:finding:{finding_index}",
        source="deterministic",
        impact_score=max(0.0, min(1.0, impact)),
        confidence=finding.confidence or 0.7,
        severity=_finding_severity(finding.severity),
        category=category,
        evidence_summary=finding.message,
        quote=finding.evidence_ref or finding.message,
        raw_data={
            "artifact_id": artifact.document_id,
            "artifact_revision_id": artifact.document_revision_id,
            "doc_type": artifact.doc_type,
            "source": "document_artifact.coherence_findings",
        },
    )


def _risk_clause_id(
    artifact: DocumentArtifact,
    risk: RiskItem,
    risk_source_clause_ids: Mapping[str, str] | None,
) -> str:
    """Physical clause UUID only for a VERIFIED, non-empty-quote risk whose per-risk
    (doc, revision, code, quote SHA256) key was pre-grounded; else the surrogate."""
    if risk_source_clause_ids and risk.source_quote_status == "VERIFIED":
        key = risk_quote_source_key(
            artifact.document_id,
            artifact.document_revision_id,
            risk.clause_ref,
            risk.source_quote,
        )
        mapped = risk_source_clause_ids.get(key) if key is not None else None
        if mapped is not None:
            try:
                return str(UUID(str(mapped)))
            except ValueError:
                pass
    return _artifact_key(artifact)


def _artifact_risk_signals(
    artifact: DocumentArtifact,
    risk_source_clause_ids: Mapping[str, str] | None,
) -> RiskBridgeResult:
    if not risk_source_clause_ids:
        # A persisted risk's VERIFIED flag is not independent proof of the
        # original document revision. Keep proposals in the artifact, but
        # never score or certify the category without a grounded clause.
        withheld = len(artifact.extracted_risks)
        return RiskBridgeResult(
            signals=(), coverage_seed={}, dropped_count=withheld,
            dropped_reasons=(
                {"quote_not_independently_verified": withheld} if withheld else {}
            ),
        )
    # Per-risk bridging keeps risk order and every score/severity/confidence
    # identical to the single call; only clause_id differs.
    signals: list[FindingSignal] = []
    coverage: dict[str, bool] = {}
    dropped: dict[str, int] = {}
    for risk in artifact.extracted_risks:
        grounded_clause = _risk_clause_id(artifact, risk, risk_source_clause_ids)
        if grounded_clause == _artifact_key(artifact):
            # A claimed VERIFIED status, with no physical clause binding,
            # cannot justify a risk signal or a coverage seed.
            dropped["quote_not_independently_verified"] = (
                dropped.get("quote_not_independently_verified", 0) + 1
            )
            continue
        one = build_risk_signals(
            [risk.model_dump(mode="json")],
            clause_id=grounded_clause,
            document_id=artifact.document_id,
            document_revision_id=artifact.document_revision_id,
            source_binding_kind=(
                "verified_clause" if grounded_clause != _artifact_key(artifact)
                else "document"
            ),
        )
        signals.extend(one.signals)
        coverage.update(one.coverage_seed)
        for reason, count in one.dropped_reasons.items():
            dropped[reason] = dropped.get(reason, 0) + count
    return RiskBridgeResult(
        signals=tuple(signals),
        coverage_seed=coverage,
        dropped_count=sum(dropped.values()),
        dropped_reasons=dropped,
    )


def _aggregate_cross_doc_inputs(
    artifacts: list[DocumentArtifact],
    risk_source_clause_ids: Mapping[str, str] | None = None,
) -> tuple[list[FindingSignal], dict[str, bool], int]:
    signals: list[FindingSignal] = []
    coverage: dict[str, bool] = {}
    finding_count = 0

    for artifact in artifacts:
        risk_result = _artifact_risk_signals(artifact, risk_source_clause_ids)
        for signal in risk_result.signals:
            signals.append(
                signal.model_copy(
                    update={
                        "raw_data": {
                            **signal.raw_data,
                            "artifact_id": artifact.document_id,
                            "artifact_revision_id": artifact.document_revision_id,
                            "doc_type": artifact.doc_type,
                            "source": "document_artifact.extracted_risks",
                        }
                    }
                )
            )
        coverage.update(risk_result.coverage_seed)

        for index, finding in enumerate(artifact.coherence_findings):
            finding_signal = _finding_signal_for_artifact(artifact, index, finding)
            if finding_signal is not None:
                signals.append(finding_signal)
                coverage[finding_signal.category] = True
                finding_count += 1

    return signals, coverage, finding_count


def _coherence_summary(
    result: EnrichedCoherenceResult,
    *,
    signal_count: int,
    finding_count: int,
    artifact_count: int,
    llm_on: bool,
    excluded_risk_count: int = 0,
) -> ProjectCoherenceResult:
    return ProjectCoherenceResult(
        overall_score=result.overall_score,
        category_scores={
            str(item.category).upper(): item.score for item in result.category_breakdown
        },
        signal_count=signal_count,
        finding_count=finding_count,
        artifact_count=artifact_count,
        llm_on=llm_on,
        insufficient_data_reasons=list(result.score_missing_dimensions or []),
        score_reason=result.score_reason,
        excluded_risk_count=excluded_risk_count,
        excluded_risk_reasons=(
            {"quote_not_independently_verified": excluded_risk_count}
            if excluded_risk_count else {}
        ),
    )


@dataclass(frozen=True)
class ArtifactSetEvaluation:
    """Canonical project-level Coherence evaluation of one artifact set."""

    summary: ProjectCoherenceResult
    score_version: str | None
    # The unmodified engine result (alerts, finding signals, breakdown) behind
    # ``summary``.  Alert reconciliation must use this, never the summary.
    engine_result: EnrichedCoherenceResult | None = None
    # Clauses the engine was evaluated with.  Artifact-set evaluation seeds
    # signals and passes no clauses, so this is empty; verified clause
    # provenance is resolved later against persisted trusted-current clauses.
    source_clauses: tuple[Any, ...] = ()


async def evaluate_artifact_set(
    artifacts: list[DocumentArtifact],
    *,
    project_id: UUID | str,
    tenant_id: UUID | str,
    llm_on: bool,
    risk_source_clause_ids: Mapping[str, str] | None = None,
    risk_source_binding_status: str = "NOT_CONFIGURED",
) -> ArtifactSetEvaluation:
    """THE canonical ProjectGraph Coherence evaluation of an artifact set.

    Used by the ProjectGraph (trusted artifacts) and by the #714 projection
    (trusted artifacts with pending proposals substituted), so both go
    through exactly the same aggregation, engine and score_version.
    Read-only: it never persists anything.
    """
    signals, coverage, finding_count = _aggregate_cross_doc_inputs(
        artifacts, risk_source_clause_ids
    )
    # Only independently grounded risk signals enter the scored engine.
    # Keep an explicit incomplete-evidence reason when proposals were withheld.
    total_proposed_risks = sum(len(artifact.extracted_risks) for artifact in artifacts)
    scored_risks = sum(s.rule_id == "EXTRACTOR-RISK" for s in signals)
    excluded_risks = total_proposed_risks - scored_risks
    source_clauses: tuple[Any, ...] = ()
    engine_result = await evaluate_coherence_async(
        list(source_clauses),
        str(project_id),
        config=EvaluationConfig(
            low_budget_mode=not llm_on,
            tenant_id=str(tenant_id),
            project_id=str(project_id),
            missing_dimensions=[
                category
                for category in ("SCOPE", "BUDGET", "TIME", "TECHNICAL", "LEGAL", "QUALITY")
                if not coverage.get(category, False)
            ],
        ),
        seed_signals=signals,
        seed_coverage=coverage,
    )
    if excluded_risks:
        # Preserve independently grounded/deterministic signals and their score.
        # With NO independently proven signals, fail closed to NULL. Otherwise
        # expose PARTIAL rather than describing a subset as complete evidence.
        # A bound N4 risk has an authenticated physical quote, but is still
        # N4's probabilistic interpretation. With other N4 risks withheld,
        # a remaining N4 seed alone does not certify the aggregate as partial.
        has_independent_evidence = any(
            signal.rule_id != "EXTRACTOR-RISK" for signal in signals
        )
        partial_score = engine_result.overall_score if has_independent_evidence else None
        engine_result = engine_result.model_copy(update={
            "overall_score": partial_score,
            "score_reason": (
                "partial_withheld_risk_provenance"
                if partial_score is not None
                else "unassessed_risk_source_lookup_unavailable"
                if risk_source_binding_status == "UNAVAILABLE"
                else "unassessed_unbound_risk_provenance"
            ),
            "score_missing_dimensions": list(dict.fromkeys([
                *(engine_result.score_missing_dimensions or []),
                "risk_provenance",
            ])),
        })
    return ArtifactSetEvaluation(
        summary=_coherence_summary(
            engine_result,
            signal_count=len(signals),
            finding_count=finding_count,
            artifact_count=len(artifacts),
            llm_on=llm_on,
            excluded_risk_count=excluded_risks,
        ),
        score_version=getattr(engine_result, "score_version", None),
        engine_result=engine_result,
        source_clauses=source_clauses,
    )


async def cross_doc_coherence(state: ProjectGraphState) -> dict[str, object]:
    started = perf_counter()
    artifacts = state.get("artifacts", [])
    project_id = state["project_id"]
    tenant_id = state["tenant_id"]
    # The source-only comparison is deliberately outside the scored Coherence
    # engine. No XLSX observation is interpreted as an approved project baseline.
    source_comparison = compare_original_source_rows(
        artifacts,
        state.get("structured_source_units", []),
        state.get("structured_document_quotes", []),
    )
    if not artifacts:
        return {
            "coherence_result": None,
            "coherence_alert_evidence": None,
            "structured_source_comparison": source_comparison,
            "node_results": _skipped("cross_doc_coherence", "no artifacts"),
        }

    llm_on = await is_coherence_llm_enabled(tenant_id)
    degraded = False
    overall_score_present = False
    signal_count = 0
    try:
        source_clause_ids = state.get("risk_source_clause_ids")
        evaluation = await evaluate_artifact_set(
            artifacts,
            project_id=project_id,
            tenant_id=tenant_id,
            llm_on=llm_on,
            risk_source_clause_ids=source_clause_ids,
            risk_source_binding_status=state.get(
                "risk_source_binding_status", "NOT_CONFIGURED"
            ),
        )
        summary = evaluation.summary
        signal_count = summary.signal_count
        overall_score_present = summary.overall_score is not None
        status = _ok("cross_doc_coherence", summary)
        # Legacy/mock evaluations may contain only a score summary. Missing
        # raw evidence must not erase that score or manufacture alerts.
        engine_result = getattr(evaluation, "engine_result", None)
        return {
            "coherence_result": summary,
            "coherence_alert_evidence": (
                CoherenceAlertEvidence(
                    alerts=tuple(engine_result.alerts),
                    source_clauses=tuple(evaluation.source_clauses),
                    score_version=evaluation.score_version,
                    artifact_revision_ids=tuple(_artifact_key(a) for a in artifacts),
                )
                if engine_result is not None
                else None
            ),
            "structured_source_comparison": source_comparison,
            "node_results": status,
        }
    except Exception as exc:  # noqa: BLE001
        degraded = True
        return {
            "coherence_result": None,
            "coherence_alert_evidence": None,
            "structured_source_comparison": source_comparison,
            "node_results": _degraded("cross_doc_coherence", str(exc)),
        }
    finally:
        duration_ms = round((perf_counter() - started) * 1000, 2)
        logger.info(
            "project_graph_cross_doc_coherence",
            project_id=str(project_id),
            tenant_id=str(tenant_id),
            artifact_count=len(artifacts),
            llm_on=llm_on,
            duration_ms=duration_ms,
            overall_score_present=overall_score_present,
            degraded=degraded,
            signal_count=signal_count,
        )


def _risk_anchor(item: RiskItem) -> str:
    return item.source or item.title


def _wbs_anchor(item: WbsActivity) -> str:
    return item.code


def _budget_anchor(item: BudgetItem) -> str:
    return item.cost_code or item.name


def _budget_fuzzy_allowed(item: BudgetItem) -> bool:
    return not item.cost_code


def _citation_anchor(item: Citation) -> str:
    return item.item


_VOLATILE_PAYLOAD_KEYS = {
    "id",
    "ids",
    "created_at",
    "updated_at",
    "timestamp",
    "timestamps",
}
_FUZZY_MATCH_THRESHOLD = 0.6
_NEEDS_REVIEW_CONFIDENCE = 0.9


@dataclass(frozen=True)
class _PayloadEntry:
    anchor: str
    raw_payload: dict[str, Any]
    normalized_payload: dict[str, Any]
    fuzzy_allowed: bool


def _is_volatile_payload_key(key: str) -> bool:
    normalized = key.lower()
    return (
        normalized in _VOLATILE_PAYLOAD_KEYS
        or normalized.endswith("_id")
        or normalized.endswith("_ids")
        or normalized.endswith("_created_at")
        or normalized.endswith("_updated_at")
        or normalized.endswith("_timestamp")
        or normalized.endswith("_timestamps")
    )


def _normalize_payload(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: _normalize_payload(nested)
            for key, nested in sorted(value.items())
            if not _is_volatile_payload_key(key)
        }
    if isinstance(value, list):
        normalized_items = [_normalize_payload(item) for item in value]
        return sorted(normalized_items, key=lambda item: json.dumps(item, sort_keys=True))
    if isinstance(value, float):
        return round(value, 6)
    return value


def _payload_entries(
    items: list[Any],
    *,
    anchor_fn: Callable[[Any], str],
    fuzzy_allowed_fn: Callable[[Any], bool] | None = None,
) -> list[_PayloadEntry]:
    return [
        _PayloadEntry(
            anchor=anchor_fn(item),
            raw_payload=item.model_dump(mode="json", exclude_none=True),
            normalized_payload=_normalize_payload(item.model_dump(mode="json", exclude_none=True)),
            fuzzy_allowed=fuzzy_allowed_fn(item) if fuzzy_allowed_fn is not None else False,
        )
        for item in items
    ]


def _normalized_text(value: str) -> str:
    return " ".join(value.casefold().split())


def _anchor_ratio(prior: _PayloadEntry, current: _PayloadEntry) -> float:
    prior_text = _normalized_text(prior.anchor)
    current_text = _normalized_text(current.anchor)
    if not prior_text or not current_text:
        return 0.0
    return SequenceMatcher(a=prior_text, b=current_text).ratio()


def _paired_entries(
    prior: list[_PayloadEntry],
    current: list[_PayloadEntry],
) -> tuple[
    list[tuple[_PayloadEntry, _PayloadEntry, float, bool]],
    list[_PayloadEntry],
    list[_PayloadEntry],
]:
    matched: list[tuple[_PayloadEntry, _PayloadEntry, float, bool]] = []
    used_prior: set[int] = set()
    used_current: set[int] = set()

    for prior_index, prior_entry in enumerate(prior):
        for current_index, current_entry in enumerate(current):
            if current_index in used_current or prior_entry.anchor != current_entry.anchor:
                continue
            matched.append((prior_entry, current_entry, 1.0, False))
            used_prior.add(prior_index)
            used_current.add(current_index)
            break

    candidates: list[tuple[float, int, int, _PayloadEntry, _PayloadEntry]] = []
    for prior_index, prior_entry in enumerate(prior):
        if prior_index in used_prior or not prior_entry.fuzzy_allowed:
            continue
        for current_index, current_entry in enumerate(current):
            if current_index in used_current or not current_entry.fuzzy_allowed:
                continue
            confidence = _anchor_ratio(prior_entry, current_entry)
            if confidence >= _FUZZY_MATCH_THRESHOLD:
                candidates.append(
                    (confidence, prior_index, current_index, prior_entry, current_entry)
                )

    for confidence, prior_index, current_index, prior_entry, current_entry in sorted(
        candidates,
        key=lambda item: item[0],
        reverse=True,
    ):
        if prior_index in used_prior or current_index in used_current:
            continue
        matched.append(
            (
                prior_entry,
                current_entry,
                confidence,
                confidence < _NEEDS_REVIEW_CONFIDENCE,
            )
        )
        used_prior.add(prior_index)
        used_current.add(current_index)

    unmatched_prior = [entry for index, entry in enumerate(prior) if index not in used_prior]
    unmatched_current = [entry for index, entry in enumerate(current) if index not in used_current]
    return matched, unmatched_prior, unmatched_current


def _collection_changes(
    *,
    object_type: ObjectType,
    prior: list[_PayloadEntry],
    current: list[_PayloadEntry],
) -> list[SemanticChange]:
    changes: list[SemanticChange] = []
    matched, unmatched_prior, unmatched_current = _paired_entries(prior, current)
    for entry in sorted(unmatched_current, key=lambda item: item.anchor):
        changes.append(
            SemanticChange(
                object_type=object_type,
                change_type="added",
                anchor=entry.anchor,
                before=None,
                after=entry.raw_payload,
                semantic_summary=f"{object_type} {entry.anchor} added",
                match_confidence=1.0,
                # A missing generated label is no more proof than a matching one.
                match_basis="generated_anchor",
                needs_review=True,
            )
        )
    for entry in sorted(unmatched_prior, key=lambda item: item.anchor):
        changes.append(
            SemanticChange(
                object_type=object_type,
                change_type="removed",
                anchor=entry.anchor,
                before=entry.raw_payload,
                after=None,
                semantic_summary=f"{object_type} {entry.anchor} removed",
                match_confidence=1.0,
                # A missing generated label is no more proof than a matching one.
                match_basis="generated_anchor",
                needs_review=True,
            )
        )
    for prior_entry, current_entry, confidence, _ in sorted(
        matched,
        key=lambda pair: pair[0].anchor,
    ):
        if prior_entry.normalized_payload == current_entry.normalized_payload:
            continue
        # PR-C2: anchors here (risk source/title, WBS code, cost code) are
        # extractor-generated labels. Equal or similar labels propose a pairing;
        # they never prove identity, so every such pairing -- and every
        # added/removed above -- is a review candidate.
        changes.append(
            SemanticChange(
                object_type=object_type,
                change_type="modified",
                anchor=prior_entry.anchor,
                before=prior_entry.raw_payload,
                after=current_entry.raw_payload,
                semantic_summary=f"{object_type} {prior_entry.anchor} modified",
                match_confidence=confidence,
                match_basis="generated_anchor",
                needs_review=True,
            )
        )
    return changes


def _compare_extraction_payloads(
    prior: DocumentArtifact,
    current: DocumentArtifact,
) -> list[SemanticChange]:
    """Compare extraction-level payloads without LLM calls."""

    return [
        *_collection_changes(
            object_type="risk",
            prior=_payload_entries(
                prior.extracted_risks,
                anchor_fn=_risk_anchor,
                fuzzy_allowed_fn=lambda _item: True,
            ),
            current=_payload_entries(
                current.extracted_risks,
                anchor_fn=_risk_anchor,
                fuzzy_allowed_fn=lambda _item: True,
            ),
        ),
        *_collection_changes(
            object_type="wbs_activity",
            prior=_payload_entries(prior.extracted_wbs, anchor_fn=_wbs_anchor),
            current=_payload_entries(current.extracted_wbs, anchor_fn=_wbs_anchor),
        ),
        *_collection_changes(
            object_type="budget_item",
            prior=_payload_entries(
                prior.bom_items,
                anchor_fn=_budget_anchor,
                fuzzy_allowed_fn=_budget_fuzzy_allowed,
            ),
            current=_payload_entries(
                current.bom_items,
                anchor_fn=_budget_anchor,
                fuzzy_allowed_fn=_budget_fuzzy_allowed,
            ),
        ),
        *_collection_changes(
            object_type="citation",
            prior=_payload_entries(prior.citations, anchor_fn=_citation_anchor),
            current=_payload_entries(current.citations, anchor_fn=_citation_anchor),
        ),
    ]


def _revision_uuid(value: str | None, *, label: str) -> UUID:
    if value is None:
        raise ValueError(f"{label} document_revision_id is required for change impact")
    return UUID(value)


async def change_impact(state: ProjectGraphState) -> dict[str, object]:
    if state.get("previous_snapshot_id") is None:
        return {
            "impact_result": None,
            "node_results": _skipped("change_impact", "no prior snapshot"),
        }

    repository = state.get("artifact_repository")
    if repository is None:
        return {
            "impact_result": None,
            "node_results": _skipped("change_impact", "artifact repository unavailable"),
        }

    try:
        changes: list[SemanticChange] = []
        from_revision_id: UUID | None = None
        to_revision_id: UUID | None = None
        for current in state.get("artifacts", []):
            superseded = await repository.list_superseded_for_document(
                project_id=state["project_id"],
                tenant_id=state["tenant_id"],
                document_id=UUID(current.document_id),
            )
            if not superseded:
                continue
            prior = superseded[0]
            from_revision_id = from_revision_id or _revision_uuid(
                prior.document_revision_id,
                label="prior",
            )
            to_revision_id = to_revision_id or _revision_uuid(
                current.document_revision_id,
                label="current",
            )
            changes.extend(_compare_extraction_payloads(prior, current))

        if from_revision_id is None or to_revision_id is None:
            return {
                "impact_result": None,
                "node_results": _skipped("change_impact", "no superseded artifacts"),
            }

        changeset = ChangeSet(
            changeset_id=uuid4(),
            project_id=state["project_id"],
            tenant_id=state["tenant_id"],
            from_revision_id=from_revision_id,
            to_revision_id=to_revision_id,
            changes=changes,
            created_at=datetime.now(UTC).replace(tzinfo=None),
        )
        report = await build_change_impact_report(changeset, state["tenant_id"])
        return {
            "impact_result": report,
            "node_results": _ok(
                "change_impact",
                {
                    "change_count": len(report.changes),
                    "from_revision_id": str(report.from_revision_id),
                    "to_revision_id": str(report.to_revision_id),
                },
            ),
        }
    except Exception as exc:  # noqa: BLE001 - ADR-013: failures are explicit.
        return {
            "impact_result": None,
            "node_results": _failed("change_impact", exc),
        }


def health(state: ProjectGraphState) -> dict[str, object]:
    try:
        artifacts = state.get("artifacts", [])
        project_id = state["project_id"]
        tenant_id = state["tenant_id"]
        canonical = state.get("canonical_project_state")
        materialization_status = state.get("canonical_materialization_status")
        # Canonical evidence originates from a verified TRUSTED+ACTIVE set only.
        # Never score a partial state when a risk could not be anchored to a
        # unique physical clause or a source revision is still pending.
        blocked_canonical = materialization_status in {
            "no_trusted_artifacts",
            "source_provenance_unavailable",
            "reconciliation_required",
        }
        if canonical is not None:
            risks = canonical.risks
            clauses = canonical.clauses
            obligations = canonical.obligations
        elif blocked_canonical:
            risks = []
            clauses = []
            obligations = []
        else:
            # Legacy callers without the trusted projection dependency remain
            # compatible. The production route supplies this dependency.
            risks = [
                ProjectRisk(entity_id=UUID(risk.source or artifact.document_id), payload=risk)
                if _is_uuid(risk.source)
                else ProjectRisk(entity_id=UUID(int=0), payload=risk)
                for artifact in artifacts
                for risk in artifact.extracted_risks
            ]
            clauses = []
            obligations = []
        coherence = state.get("coherence_result")
        coherence_result: ProjectCoherenceResult | None
        if isinstance(coherence, dict):
            coherence_result = ProjectCoherenceResult.model_validate(coherence)
        else:
            coherence_result = coherence
        # Coverage is read from the state being scored (bound by fingerprint);
        # missing/stale => unknown => null risk dimension. A true block
        # (no usable source) has no state and keeps the withheld text below.
        risk_coverage = resolve_coverage(canonical) if canonical is not None else None
        risk_signal = score_risk_dimension(
            risks,
            assessment_ran=bool(artifacts) and not blocked_canonical,
            extraction_quality=_artifact_confidence(artifacts),
            withheld_risks=max(
                0, sum(len(a.extracted_risks) for a in artifacts) - len(risks)
            ) if canonical is not None else 0,
            critique_assessed=bool(artifacts)
            and all(a.confidence_score is not None for a in artifacts),
            coverage=risk_coverage,
        )
        contract_signal = score_contract_dimension(
            clauses,
            obligations,
            coherence_subscore=coherence_subscore_from_result(coherence_result),
        )
        if blocked_canonical:
            note = f"canonical state withheld: {materialization_status}"
            risk_signal = risk_signal.model_copy(update={"missing_data": [note]})
            contract_signal = contract_signal.model_copy(update={"missing_data": [note]})
        vector = assemble_health_vector(
            project_id,
            tenant_id,
            signals=[
                risk_signal,
                contract_signal,
                score_documentation_dimension(_documentation_health_signal(artifacts)),
                score_governance_dimension(None),
            ],
            prior_composite=None,
            risk_coverage=risk_coverage,
        )
        return {
            "health_result": vector.model_dump(mode="json"),
            "node_results": _ok("health", {"composite_score": vector.composite_score}),
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "health_result": None,
            "node_results": _degraded("health", str(exc)),
        }


def _is_uuid(value: str | None) -> bool:
    if value is None:
        return False
    try:
        UUID(value)
    except ValueError:
        return False
    return True


def _artifact_confidence(artifacts: list[DocumentArtifact]) -> float | None:
    scores = [
        artifact.confidence_score for artifact in artifacts if artifact.confidence_score is not None
    ]
    if not scores:
        return None
    return sum(scores) / len(scores)


def _documentation_health_signal(
    artifacts: list[DocumentArtifact],
) -> DocumentationHealthSignal | None:
    signals = [
        artifact.documentation_health_signal
        for artifact in artifacts
        if artifact.documentation_health_signal is not None
    ]
    if not signals:
        return None
    return DocumentationHealthSignal(
        total_count=sum(signal.total_count for signal in signals),
        failed_count=sum(signal.failed_count for signal in signals),
        degraded_count=sum(signal.degraded_count for signal in signals),
        skipped_count=sum(signal.skipped_count for signal in signals),
        failed_nodes=[node for signal in signals for node in signal.failed_nodes],
        degraded_nodes=[node for signal in signals for node in signal.degraded_nodes],
        skipped_nodes=[node for signal in signals for node in signal.skipped_nodes],
    )


def snapshot_delta(state: ProjectGraphState) -> dict[str, object]:
    changed_artifact_ids = [_artifact_key(artifact) for artifact in state.get("artifacts", [])]
    return {
        "changed_artifact_ids": changed_artifact_ids,
        "node_results": _ok(
            "snapshot_delta",
            {
                "changed_artifact_count": len(changed_artifact_ids),
                "previous_snapshot_id": str(state.get("previous_snapshot_id"))
                if state.get("previous_snapshot_id") is not None
                else None,
            },
        ),
    }


def _snapshot_health_identity(vector: dict[str, object]) -> dict[str, object]:
    """Compare immutable evidence and outcomes, not time elapsed on a graph retry."""
    b10 = vector.get("b10")
    if not isinstance(b10, dict):
        return vector
    return {**vector, "b10": {key: value for key, value in b10.items() if key != "cutoff"}}


async def _health_for_graph_snapshot(
    state: ProjectGraphState, health_vector: dict[str, object], captured_at: datetime,
) -> dict[str, object]:
    scoring = state.get("b10_scoring")
    if scoring is None:
        return health_vector
    report = await scoring.evaluate(state["project_id"], state["tenant_id"], snapshot_cutoff(captured_at))
    return {**health_vector, "b10": report.model_dump(mode="json")}


async def write_snapshot(state: ProjectGraphState) -> dict[str, Any]:
    """Record the completed graph state without turning null coherence into a score."""
    repository = state.get("snapshot_repository")
    if repository is None:
        return {
            "snapshot_id": None,
            "node_results": _skipped("write_snapshot", "snapshot repository unavailable"),
        }
    coherence = state.get("coherence_result")
    if isinstance(coherence, dict):
        coherence = ProjectCoherenceResult.model_validate(coherence)
    if coherence is None or not isinstance(state.get("health_result"), dict):
        return {
            "snapshot_id": None,
            "node_results": _skipped("write_snapshot", "project coherence or health unavailable"),
        }

    from src.temporal.domain.project_snapshot import ProjectSnapshot, SnapshotTrigger

    artifact_revisions = [_artifact_key(artifact) for artifact in state.get("artifacts", [])]
    counts = {
        "project_graph": True,
        "artifact_count": len(artifact_revisions),
        "artifact_revision_ids": artifact_revisions,
        "coherence_llm_on": coherence.llm_on,
        "score_reason": coherence.score_reason,
        "score_version": state.get("coherence_score_version"),
        "missing_dimensions": list(coherence.insufficient_data_reasons),
    }
    health_vector = state["health_result"]
    if health_vector is None:
        raise ValueError("cannot persist a snapshot without a health result")
    try:
        now = datetime.now(UTC).replace(tzinfo=None)
        health_vector = await _health_for_graph_snapshot(state, health_vector, now)
        previous = await repository.latest(state["project_id"], state["tenant_id"])
        if previous is not None and isinstance(
            previous.health_vector.get("single_document_coverage"), dict
        ):
            # This vector has no single-document assessment of its own; it must not erase the
            # one already written for the approved revision (nor the key that identifies it).
            health_vector = {
                **health_vector,
                **{
                    key: previous.health_vector.get(key)
                    for key in (
                        "single_document_coverage",
                        "single_document_evidence_granularity",
                        "single_document_classification_method_version",
                    )
                },
            }
            carried = previous.counts.get("health_approved_revision_id")
            if carried is not None:
                counts = {**counts, "health_approved_revision_id": carried}
        if (
            previous is not None
            and previous.trigger is SnapshotTrigger.GRAPH_COMPLETED
            and previous.counts == counts
            and _snapshot_health_identity(previous.health_vector) == _snapshot_health_identity(health_vector)
            and previous.coherence_subscore == coherence.overall_score
        ):
            return {
                "snapshot_id": previous.snapshot_id,
                "node_results": _ok("write_snapshot", {"snapshot_reused": True}),
            }
        snapshot = ProjectSnapshot(
            snapshot_id=uuid4(),
            project_id=state["project_id"],
            tenant_id=state["tenant_id"],
            captured_at=now,
            trigger=SnapshotTrigger.GRAPH_COMPLETED,
            health_vector=health_vector,
            coherence_subscore=coherence.overall_score,
            counts=counts,
            source_event_id=state.get("trigger_event_id"),
            created_at=now,
        )
        persisted = await repository.append_snapshot(snapshot)
        return {
            "snapshot_id": persisted.snapshot_id,
            "node_results": _ok("write_snapshot", {"snapshot_reused": False}),
        }
    except Exception as exc:  # no success state is emitted for a failed durable write
        return {"snapshot_id": None, "node_results": _failed("write_snapshot", exc)}


async def alert_correlation(state: ProjectGraphState) -> dict[str, Any]:
    """Reconcile the RAW Coherence alerts through the supplied Alerts runner.

    The runner receives ``evaluation.alerts`` and the source clauses captured by
    ``cross_doc_coherence``.  Alerts are never reconstructed from the
    ``ProjectCoherenceResult`` summary: without raw evidence the node is SKIPPED.
    """
    runner = state.get("alert_correlation_runner")
    if runner is None:
        return {
            "node_results": _skipped(
                "alert_correlation", "alert correlation integration unavailable"
            ),
        }
    evidence = state.get("coherence_alert_evidence")
    if evidence is None:
        return {
            "node_results": _skipped("alert_correlation", "raw coherence evaluation unavailable"),
        }
    try:
        outcome = await runner.correlate(
            project_id=state["project_id"],
            tenant_id=state["tenant_id"],
            coherence_result=state.get("coherence_result"),
            evaluation_alerts=evidence.alerts,
            source_clauses=evidence.source_clauses,
        )
        return {"node_results": _ok("alert_correlation", dict(outcome))}
    except Exception as exc:  # no silent correlation success
        return {"node_results": _failed("alert_correlation", exc)}


def hitl_routing(state: ProjectGraphState) -> dict[str, Any]:
    """Expose the existing Alert review surface from the actual reconciliation.

    Read-only: nothing is approved, resolved or dismissed here.  Without a
    successful ``alert_correlation`` the node stays SKIPPED (fail-closed: absence
    of evidence is never reported as "nothing needs review").
    """
    correlation = next(
        (
            item
            for item in reversed(state.get("node_results", []))
            if item.node == "alert_correlation"
        ),
        None,
    )
    data = correlation.data if correlation is not None else None
    if (
        correlation is None
        or correlation.status is not NodeStatus.OK
        or not isinstance(data, dict)
        or not isinstance(data.get("review_alert_ids"), list)
    ):
        return {
            "node_results": _skipped(
                "hitl_routing", "alert reconciliation unavailable; review routing not evaluated"
            ),
        }
    review_ids = [str(alert_id) for alert_id in data["review_alert_ids"]]
    return {
        "node_results": _ok(
            "hitl_routing",
            {
                "review_surface": "alerts",
                "requires_human_review_count": len(review_ids),
                "review_alert_ids": review_ids,
                "auto_approved": False,
            },
        ),
    }


async def is_project_graph_enabled(tenant_id: UUID) -> bool:
    """Resolve the per-tenant ProjectGraph gate, failing closed."""

    try:
        from src.alerts.adapters.persistence.tenant_repository import (
            SqlAlchemyTenantRepository,
        )
        from src.config import settings
        from src.core.database import get_raw_session
        from src.core.feature_flags import TenantFlagsService

        async with get_raw_session() as session:
            return await TenantFlagsService(
                tenant_repository=SqlAlchemyTenantRepository(session),
                settings=settings,
            ).is_enabled(tenant_id, "feature_v3_project_graph")
    except Exception as exc:  # noqa: BLE001 - live ProjectGraph invocation must fail closed.
        logger.warning(
            "feature_v3_project_graph_resolution_failed",
            tenant_id=str(tenant_id),
            error=str(exc),
        )
        return False


async def is_coherence_llm_enabled(tenant_id: UUID) -> bool:
    """Resolve the per-tenant coherence LLM gate, failing closed."""

    try:
        from src.alerts.adapters.persistence.tenant_repository import (
            SqlAlchemyTenantRepository,
        )
        from src.config import settings
        from src.core.database import get_raw_session
        from src.core.feature_flags import TenantFlagsService

        async with get_raw_session() as session:
            return await TenantFlagsService(
                tenant_repository=SqlAlchemyTenantRepository(session),
                settings=settings,
            ).is_enabled(tenant_id, "feature_v3_coherence_llm")
    except Exception as exc:  # noqa: BLE001 - coherence LLM gate must fail closed.
        logger.warning(
            "feature_v3_coherence_llm_resolution_failed",
            tenant_id=str(tenant_id),
            error=str(exc),
        )
        return False


def build_project_graph() -> CompiledStateGraph[
    ProjectGraphState,
    None,
    ProjectGraphState,
    ProjectGraphState,
]:
    """Build the serial Tier-2 graph skeleton."""

    workflow = StateGraph[ProjectGraphState, None, ProjectGraphState, ProjectGraphState](
        ProjectGraphState
    )
    workflow.add_node(
        "load_current_artifacts",
        load_current_artifacts,
        input_schema=ProjectGraphState,
    )
    workflow.add_node("align_entities", align_entities, input_schema=ProjectGraphState)
    workflow.add_node("cross_doc_coherence", cross_doc_coherence, input_schema=ProjectGraphState)
    workflow.add_node("change_impact", change_impact, input_schema=ProjectGraphState)
    workflow.add_node("health", health, input_schema=ProjectGraphState)
    workflow.add_node("snapshot_delta", snapshot_delta, input_schema=ProjectGraphState)
    workflow.add_node("write_snapshot", write_snapshot, input_schema=ProjectGraphState)
    workflow.add_node("alert_correlation", alert_correlation, input_schema=ProjectGraphState)
    workflow.add_node(
        "hitl_routing",
        RunnableLambda(hitl_routing),
        input_schema=ProjectGraphState,
    )

    workflow.set_entry_point("load_current_artifacts")
    workflow.add_edge("load_current_artifacts", "align_entities")
    workflow.add_edge("align_entities", "cross_doc_coherence")
    workflow.add_edge("cross_doc_coherence", "change_impact")
    workflow.add_edge("change_impact", "health")
    workflow.add_edge("health", "snapshot_delta")
    workflow.add_edge("snapshot_delta", "write_snapshot")
    workflow.add_edge("write_snapshot", "alert_correlation")
    workflow.add_edge("alert_correlation", "hitl_routing")
    workflow.add_edge("hitl_routing", END)
    return workflow.compile()


__all__ = [
    "PROJECT_GRAPH_NODE_ORDER",
    "build_project_graph",
    "cross_doc_coherence",
    "change_impact",
    "is_coherence_llm_enabled",
    "is_project_graph_enabled",
]
