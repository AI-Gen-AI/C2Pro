"""A26/A18 preparation: read exact R7 evidence and expose withheld states.

No numeric evaluation on GET. Until A17 and the calibration-gated A26
engine are integrated, the exposure contract is deliberately scoreless.
"""
from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.analysis.domain.contracts import Severity
from src.analysis.domain.trust import artifact_digest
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

# Exact existing candidate binding and live pending / finalized approved scope.
_REVIEW_FACTS = text("""
SELECT DISTINCT ON (a.artifact_id)
       a.artifact_id, a.artifact_version, a.artifact_hash, a.payload,
       a.document_revision_id, r.id AS review_id, r.document_id,
       r.review_metadata, r.item_data, r.lineage_generation, r.lineage_fencing_token,
       (a.trust_state = 'trusted') AS finalized,
       o.operation_metadata -> 'authority' AS authority,
       coalesce(events.entries, '[]'::jsonb) AS entries,
       (SELECT max(d.ledger_revision) FROM public.hitl_finding_decisions d
        WHERE d.review_row_id = r.id AND d.tenant_id = r.tenant_id) AS ledger_revision
FROM public.document_artifacts a
JOIN public.review_items r ON r.tenant_id = a.tenant_id AND r.project_id = a.project_id
 AND r.document_id = a.document_id
 AND r.review_metadata -> 'candidate_binding' ->> 'artifact_id' = a.artifact_id::text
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


@dataclass(frozen=True)
class ReviewFact:
    revision_id: str
    artifact_id: str
    source_item_id: str
    dimension: str
    severity: str
    state: str
    event_id: str | None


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
    except (ValidationError, ValueError):
        return None


def _signed(row: Mapping[str, Any], project: UUID, tenant: UUID) -> bool:
    authority = row.get("authority")
    if not isinstance(authority, dict) or authority.get("version") != 1:
        return False
    receipt = authority.get("receipt")
    return isinstance(receipt, dict) and authority.get("tenant_id") == str(tenant) and (
        authority.get("project_id") == str(project)
        and authority.get("review_row_id") == str(row["review_id"])
        and receipt.get("project_id") == str(project)
        and receipt.get("review_row_id") == str(row["review_id"])
        and receipt.get("artifact_id") == str(row["artifact_id"])
        and receipt.get("artifact_version") == row["artifact_version"]
        and receipt.get("artifact_hash") == row["artifact_hash"]
        and receipt.get("generation") == row["lineage_generation"]
        and receipt.get("fencing_token") == row["lineage_fencing_token"]
        and type(receipt.get("ledger_revision")) is int
        and receipt["ledger_revision"] == row["ledger_revision"]
        and receipt.get("signable_as_is") is True
    )


def facts_from_review(row: Mapping[str, Any], project: UUID, tenant: UUID) -> list[ReviewFact]:
    payload = row.get("payload")
    if not isinstance(payload, dict) or artifact_digest(payload) != row["artifact_hash"]:
        return []
    finalized = row["finalized"] is True
    if finalized and not _signed(row, project, tenant):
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
        if finalized and (event is None or event["action"] != "CONFIRMED"):
            continue
        effective = event if event and event["action"] in {"CONFIRMED", "CORRECTION_PROPOSED"} else None
        classification = effective_classification(risk, effective)
        if classification is not None:
            facts.append(ReviewFact(
                str(row["document_revision_id"]), str(row["artifact_id"]), source_id,
                *classification, "CONFIRMED" if finalized else "PENDING",
                str(event["event_id"]) if event else None,
            ))
    return facts


def withheld_exposure(
    dimensions: Sequence[str], *, coverage_gaps: bool, approval_pending: bool, stale: bool,
) -> ExposureSummary:
    def reason(dim: str) -> Reason:
        if dim not in dimensions:
            return "INSUFFICIENT_EVIDENCE"
        return "EVALUATION_PENDING" if stale else "CALIBRATION_PENDING"

    headline: Reason = (
        "COVERAGE_GAPS" if coverage_gaps else
        "PENDING_APPROVAL" if approval_pending else
        "EVALUATION_PENDING" if stale else
        "CALIBRATION_PENDING" if dimensions else "INSUFFICIENT_EVIDENCE"
    )
    return ExposureSummary(
        validated=None, projected=None, pending_reason=headline,
        sub_scores=[ExposureDimension(dimension=Dimension(d), validated=None, projected=None,
                                     pending_reason=reason(d)) for d in DIMENSIONS],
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


async def attach_exposure(
    summary: DashboardSummary, db: AsyncSession, project: UUID, tenant: UUID,
) -> DashboardSummary:
    if os.getenv("C2PRO_SCORE_EXPOSURE") != "1":
        return summary
    rows = (await db.execute(_REVIEW_FACTS, {"project": project, "tenant": tenant})).mappings().all()
    facts = [fact for row in rows for fact in facts_from_review(row, project, tenant)]
    gaps = any(_has_coverage_gaps(row) for row in rows)
    pending = summary.score_reason == CONTRACT_PENDING_APPROVAL or any(not row["finalized"] for row in rows)
    stale = bool(getattr(summary, "evaluation_is_stale", False))
    exposure = withheld_exposure(
        [fact.dimension for fact in facts], coverage_gaps=gaps, approval_pending=pending, stale=stale,
    )
    return summary.model_copy(update={"exposure": exposure})
