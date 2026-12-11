"""A26/A18: exact R7 inputs, A17 outcome storage, read-only dashboard."""
from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from uuid import UUID

import yaml
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.analysis.domain.contracts import Severity
from src.analysis.domain.trust import artifact_digest
from src.coherence.application.validated_findings_evidence import (
    ExposureBands,
    ExposureFact,
    ExposureScore,
    ScorePair,
    calculate_exposure_score,
)
from src.coherence.domain.exposure_contract import (
    DIMENSIONS,
    ExposureDimension,
    ExposureSummary,
    Reason,
)
from src.coherence.domain.score_reasons import CONTRACT_PENDING_APPROVAL
from src.evidence.domain.models import Dimension
from src.modules.hitl.domain.finding_decision import FindingClassification
from src.modules.hitl.domain.finding_source_membership import risk_source_item_id

if TYPE_CHECKING:
    from src.coherence.models import DashboardSummary

_REVIEW_FACTS = text("""
SELECT DISTINCT ON (a.artifact_id)
       a.artifact_id, a.artifact_version, a.artifact_hash, a.payload,
       a.document_revision_id, r.id AS review_id,
       r.review_metadata, r.item_data, r.lineage_generation, r.lineage_fencing_token,
       (a.trust_state = 'trusted') AS finalized, o.operation_metadata -> 'authority' AS authority,
       coalesce(events.entries, '[]'::jsonb) AS entries,
       (SELECT max(d.ledger_revision) FROM public.hitl_finding_decisions d
        WHERE d.review_row_id = r.id AND d.tenant_id = r.tenant_id) AS ledger_revision
FROM public.document_artifacts a
JOIN public.review_items r ON r.tenant_id = a.tenant_id AND r.project_id = a.project_id
 AND r.document_id = a.document_id AND r.review_metadata -> 'candidate_binding' ->> 'artifact_id' = a.artifact_id::text
 AND r.review_metadata -> 'candidate_binding' ->> 'artifact_version' = a.artifact_version::text
 AND r.review_metadata -> 'candidate_binding' ->> 'artifact_hash' = a.artifact_hash
 AND r.review_metadata -> 'candidate_binding' ->> 'document_id' = a.document_id::text
JOIN public.document_revisions v ON v.revision_id = a.document_revision_id
 AND v.document_id = a.document_id AND v.tenant_id = a.tenant_id
LEFT JOIN public.resume_operations o ON o.review_row_id = r.id AND o.tenant_id = r.tenant_id
 AND o.project_id = r.project_id AND o.document_id = r.document_id
 AND o.thread_id = r.thread_id AND o.source_checkpoint_id = r.checkpoint_id
LEFT JOIN LATERAL (
    SELECT jsonb_agg(jsonb_build_object(
        'event_id', d.event_id, 'source_ordinal', d.source_ordinal, 'source_item_id', d.source_item_id,
        'action', d.action, 'classification',
        r.review_metadata -> 'finding_decision_classification' -> d.event_id::text)
        ORDER BY d.ledger_revision) AS entries
    FROM public.hitl_finding_decisions d
    WHERE d.tenant_id = r.tenant_id AND d.review_row_id = r.id
      AND d.document_id = a.document_id AND d.document_revision_id = a.document_revision_id
      AND d.artifact_id = a.artifact_id AND d.artifact_version = a.artifact_version
      AND d.artifact_hash = a.artifact_hash AND d.finding_kind = 'RISK'
      AND d.generation = r.lineage_generation AND d.fencing_token = r.lineage_fencing_token
      AND d.thread_id = r.thread_id AND d.checkpoint_id = r.checkpoint_id
) events ON true
WHERE a.tenant_id = :tenant AND a.project_id = :project
 AND r.review_metadata ->> 'trust_candidate_required' = 'true'
 AND a.payload -> 'structured_source' IS NULL
 AND ((a.trust_state = 'trusted' AND a.lifecycle_status = 'active'
       AND r.current_status::text = 'APPROVED' AND o.phase = 'FINALIZED_APPROVED'
       AND o.decision = 'approve')
   OR (a.trust_state = 'proposed' AND v.valid_to IS NULL
       AND r.current_status::text IN ('PENDING_REVIEW_REQUIRED','PENDING_REVIEW_CONDITIONAL','ESCALATED')
       AND EXISTS (SELECT 1 FROM public.document_processing_operations p
         WHERE p.tenant_id = a.tenant_id AND p.document_id = a.document_id
           AND p.revision_id = a.document_revision_id AND p.stage = 'ANALYSIS'
           AND p.generation = r.lineage_generation AND p.fencing_token = r.lineage_fencing_token)))
ORDER BY a.artifact_id, r.created_at DESC, r.id DESC
""")


def effective_classification(risk: Mapping[str, Any], event: Mapping[str, Any] | None) -> tuple[str, str] | None:
    raw_dimension = str(risk.get("category") or "").upper()
    dimension = {"SCHEDULE": "TIME", "FINANCIAL": "BUDGET"}.get(raw_dimension, raw_dimension)
    severity = str(risk.get("severity") or risk.get("impact") or "").upper()
    try:
        if event and event.get("classification") is not None:
            override = FindingClassification.model_validate(event["classification"])
            dimension = override.dimension.value if override.dimension else dimension
            severity = override.severity.value if override.severity else severity
        return Dimension(dimension).value, Severity(severity).value
    except ValueError:
        return None


def _signed(row: Mapping[str, Any], project: UUID, tenant: UUID) -> bool:
    authority = row.get("authority")
    if not isinstance(authority, dict) or authority.get("version") != 1 or authority.get("tenant_id") != str(tenant):
        return False
    identity = {"project_id": str(project), "review_row_id": str(row["review_id"])}
    receipt = authority.get("receipt")
    expected = {**identity, "artifact_id": str(row["artifact_id"]), "artifact_version": row["artifact_version"],
                "artifact_hash": row["artifact_hash"], "generation": row["lineage_generation"],
                "fencing_token": row["lineage_fencing_token"], "ledger_revision": row["ledger_revision"]}
    return (isinstance(receipt, dict) and receipt.get("signable_as_is") is True
            and type(receipt.get("ledger_revision")) is int
            and all(authority.get(k) == v for k, v in identity.items())
            and all(receipt.get(k) == v for k, v in expected.items()))


def facts_from_review(row: Mapping[str, Any], project: UUID, tenant: UUID) -> list[ExposureFact]:
    payload = row.get("payload")
    finalized = row["finalized"] is True
    if not isinstance(payload, dict) or artifact_digest(payload) != row["artifact_hash"] or (
        finalized and not _signed(row, project, tenant)
    ):
        return []
    risks = payload.get("extracted_risks")
    if not isinstance(risks, list):
        return []
    facts = []
    for ordinal, risk in enumerate(risks):
        # PAGE_LOCATED is not independent certification of PDF coverage or recall.
        if not isinstance(risk, dict) or risk.get("source_quote_status") != "VERIFIED" or not (
            isinstance(risk.get("source_quote"), str) and risk["source_quote"].strip()
            and risk.get("page_verification_status") == "PAGE_LOCATED"
            and type(risk.get("page_number")) is int and risk["page_number"] > 0
        ):
            continue
        source_id = risk_source_item_id(risk)
        events = [e for e in row["entries"] if e["source_ordinal"] == ordinal and e["source_item_id"] == source_id]
        event = events[-1] if events else None
        action = event["action"] if event else None
        if action == "DISMISSED" or (finalized and action != "CONFIRMED"):
            continue
        effective = event if action in {"CONFIRMED", "CORRECTION_PROPOSED"} else None
        classification = effective_classification(risk, effective)
        if classification is not None:
            facts.append(ExposureFact(
                canonical_key=f"{row['document_revision_id']}:{source_id}",
                dimension=classification[0], severity=classification[1],
                state="CONFIRMED" if finalized else "PENDING",
                evidence_id=f"{row['artifact_id']}:{ordinal}:{source_id}",
            ))
    return facts


def withheld_exposure(
    dimensions: Sequence[str], *, coverage_gaps: bool, approval_pending: bool, stale: bool,
    scored: ExposureScore | None = None,
) -> ExposureSummary:
    def pair_fields(pair: ScorePair, *, dim: str | None = None) -> dict[str, Any]:
        reason: Reason | None = None
        validated = pair.validated
        if dim is None and coverage_gaps:
            validated, reason = None, "COVERAGE_GAPS"
        elif dim is None and approval_pending and validated is None:
            reason = "PENDING_APPROVAL"
        elif stale and (dim is None or dim in dimensions):
            reason = "EVALUATION_PENDING"
        elif scored is None:
            reason = "CALIBRATION_PENDING" if (dim in dimensions if dim else dimensions) else "INSUFFICIENT_EVIDENCE"
        elif validated is None or pair.projected is None:
            reason = "PENDING_APPROVAL" if pair.projected is not None else "INSUFFICIENT_EVIDENCE"
        return {"validated": validated, "projected": pair.projected, "pending_reason": reason}

    empty = ScorePair(None, None)
    return ExposureSummary(
        **pair_fields(scored.global_score if scored else empty),
        sub_scores=[ExposureDimension(dimension=Dimension(d),
            **pair_fields(scored.dimensions[d] if scored else empty, dim=d)) for d in DIMENSIONS],
    )


def _has_coverage_gaps(row: Mapping[str, Any]) -> bool:
    from src.modules.hitl.application.resume_workflow_use_case import (
        N4CoverageGapsError,
        require_n4_coverage_ready,
    )
    try:
        require_n4_coverage_ready(
            SimpleNamespace(metadata=row["review_metadata"], item_data=row["item_data"]), approve=True,
        )
    except N4CoverageGapsError:
        return True
    return False


MEMBER = "a26_exposure"


async def _inputs(db: AsyncSession, project: UUID, tenant: UUID) -> tuple[list[ExposureFact], bool, bool, str, ExposureBands | None]:
    rows = [dict(row) for row in (await db.execute(_REVIEW_FACTS, {"project": project, "tenant": tenant})).mappings().all()]
    facts = [fact for row in rows for fact in facts_from_review(row, project, tenant)]
    gaps = any(_has_coverage_gaps(row) for row in rows)
    pending = any(not row["finalized"] for row in rows)
    raw = yaml.safe_load(Path(__file__).with_name("exposure_bands.yaml").read_text())
    bands = ExposureBands(**raw) if isinstance(raw, dict) and raw.get("calibrated") is True else None
    basis = artifact_digest({"config": raw, "facts": [vars(f) for f in facts], "gaps": gaps, "pending": pending})
    return facts, gaps, pending, basis, bands


async def prepare_exposure(db: AsyncSession, project: UUID, tenant: UUID) -> dict[str, Any]:
    facts, gaps, pending, basis, bands = await _inputs(db, project, tenant)
    scored = calculate_exposure_score(facts, bands) if bands else None
    result = withheld_exposure([f.dimension for f in facts], coverage_gaps=gaps,
                              approval_pending=pending, stale=False, scored=scored)
    return {"basis": basis, "summary": result.model_dump(mode="json")}


async def _b1_exposure(db: AsyncSession, project: UUID, tenant: UUID) -> ExposureSummary | None:
    """ADR-034 B1 selective run: exposure from the TRUSTED projection plus pending findings."""
    from src.analysis.domain.selective_review import enabled
    from src.coherence.application.b1_exposure import b1_bands, load_b1_inputs

    if not enabled():
        return None
    try:
        async with db.begin_nested():
            inputs = await load_b1_inputs(db, project, tenant)
    except Exception:  # noqa: BLE001 - never block the trusted dashboard
        return None
    facts = inputs.facts
    if not facts and not inputs.unscored_pending:
        return None
    scored = calculate_exposure_score(facts, b1_bands()) if facts else None
    summary = withheld_exposure([f.dimension for f in facts], coverage_gaps=False,
                                approval_pending=False, stale=False, scored=scored)
    return summary.model_copy(update={
        "unscored_pending_count": inputs.unscored_pending,
        "coverage_incomplete": inputs.coverage_incomplete,
        "unexamined_pages": inputs.unexamined_pages,
    })


async def attach_exposure(
    summary: DashboardSummary, db: AsyncSession, project: UUID, tenant: UUID,
    *, stored: object = None, approved: bool = False,
) -> DashboardSummary:
    b1 = await _b1_exposure(db, project, tenant)
    if b1 is not None:
        return summary.model_copy(update={"exposure": b1})
    if os.getenv("C2PRO_SCORE_EXPOSURE") != "1":
        return summary
    facts, gaps, pending, basis, bands = await _inputs(db, project, tenant)
    pending = pending or summary.score_reason == CONTRACT_PENDING_APPROVAL
    if approved and not summary.evaluation_is_stale and isinstance(stored, dict) and stored.get("basis") == basis:
        try:
            result = ExposureSummary.model_validate(stored["summary"])
            if tuple(p.dimension for p in result.sub_scores) != DIMENSIONS:
                raise ValueError("invalid exposure dimensions")
            if bands is None and any(p.validated is not None or p.projected is not None for p in [result, *result.sub_scores]):
                raise ValueError("uncalibrated numeric result")
            if gaps or summary.score_reason == CONTRACT_PENDING_APPROVAL:
                result = result.model_copy(update={"validated": None, "pending_reason": "COVERAGE_GAPS" if gaps else "PENDING_APPROVAL"})
            return summary.model_copy(update={"exposure": result})
        except (ValueError, KeyError):
            pass
    return summary.model_copy(update={"exposure": withheld_exposure(
        [f.dimension for f in facts], coverage_gaps=gaps, approval_pending=pending,
        stale=summary.evaluation_is_stale or approved,
    )})
