"""A17: evaluate the current approved revision, using existing Score storage."""
from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace
from uuid import UUID

import structlog
from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from src.coherence.adapters.persistence.models import CoherenceResultORM
from src.coherence.adapters.persistence.withheld_evaluation import (
    WithheldEvaluation,
    latest_withheld_evaluation,
    record_withheld_evaluation,
)
from src.coherence.domain.score_reasons import NOT_EVALUATED

logger = structlog.get_logger()


@dataclass(frozen=True)
class ApprovedRevision:
    revision_id: UUID
    artifact_id: UUID

    def metadata(self) -> dict[str, str]:
        # A correction can produce a new artifact of the SAME source revision.
        return {"a17_approved_revision_id": str(self.revision_id),
                "a17_approved_artifact_id": str(self.artifact_id)}


_LATEST = text("""
SELECT a.document_revision_id, a.artifact_id
FROM public.review_items r
JOIN public.resume_operations o ON o.review_row_id = r.id AND o.tenant_id = r.tenant_id
 AND o.project_id = r.project_id AND o.document_id = r.document_id
JOIN public.document_artifacts a
 ON a.tenant_id = r.tenant_id AND a.project_id = r.project_id AND a.document_id = r.document_id
 AND cast(a.artifact_id as text) = r.review_metadata -> 'candidate_binding' ->> 'artifact_id'
 AND cast(a.artifact_version as text) = r.review_metadata -> 'candidate_binding' ->> 'artifact_version'
 AND a.artifact_hash = r.review_metadata -> 'candidate_binding' ->> 'artifact_hash'
WHERE r.tenant_id = :tenant AND r.project_id = :project
 AND r.current_status = 'APPROVED' AND r.approved_at IS NOT NULL
 AND o.phase = 'FINALIZED_APPROVED'
 AND a.trust_state = 'trusted' AND a.lifecycle_status = 'active'
 AND a.document_revision_id IS NOT NULL
ORDER BY o.updated_at DESC, o.id DESC
LIMIT 1
""")


async def latest_approval(db: AsyncSession, project: UUID, tenant: UUID) -> ApprovedRevision | None:
    row = (await db.execute(_LATEST, {"project": project, "tenant": tenant})).first()
    return ApprovedRevision(*row) if row is not None else None


async def load_outcome(
    db: AsyncSession, project: UUID, tenant: UUID, approval: ApprovedRevision,
) -> tuple[CoherenceResultORM | None, WithheldEvaluation | None]:
    scored = await db.scalar(select(CoherenceResultORM).where(
        CoherenceResultORM.project_id == project,
        CoherenceResultORM.tenant_id == tenant,
        CoherenceResultORM.scoring_snapshot.contains(approval.metadata()),
    ).order_by(CoherenceResultORM.calculated_at.desc()).limit(1))
    if scored is not None:
        return scored, None
    withheld = await latest_withheld_evaluation(
        db, project_id=project, tenant_id=tenant, approval_metadata=approval.metadata(),
    )
    return None, withheld


def enqueue(project: UUID, tenant: UUID, approval: ApprovedRevision) -> None:
    """Best effort; the committed approval itself is the recovery source."""
    try:
        from src.core.tasks.approved_evaluation import evaluate_approved_revision

        evaluate_approved_revision.apply_async(
            kwargs={"project_id": str(project), "tenant_id": str(tenant),
                    "approved_revision_id": str(approval.revision_id),
                    "artifact_id": str(approval.artifact_id)},
            retry=False,
        )
    except Exception:
        logger.warning("a17_publication_failed", project_id=str(project), exc_info=True)


async def dashboard_evaluation(
    db: AsyncSession, project: UUID, tenant: UUID,
) -> tuple[ApprovedRevision | None, CoherenceResultORM | None, WithheldEvaluation | None]:
    approval = await latest_approval(db, project, tenant)
    if approval is None:
        return None, None, None
    scored, withheld = await load_outcome(db, project, tenant, approval)
    if scored is None and withheld is None:
        enqueue(project, tenant, approval)
    return approval, scored, withheld


async def enqueue_after_approval(project: UUID, tenant: UUID, artifact: UUID) -> None:
    from src.core.database import get_session_with_tenant

    try:
        async with get_session_with_tenant(tenant) as db:
            approval = await latest_approval(db, project, tenant)
        if approval is not None and approval.artifact_id == artifact:
            enqueue(project, tenant, approval)
    except Exception:
        logger.warning("a17_post_approval_dispatch_failed", project_id=str(project), exc_info=True)


async def evaluate(db: AsyncSession, project: UUID, tenant: UUID, approval: ApprovedRevision) -> None:
    from src.coherence.application.project_exposure import MEMBER, prepare_exposure
    from src.coherence.router import CoherenceEvaluateRequest, _evaluate_project_coherence

    metadata = {**approval.metadata(), MEMBER: await prepare_exposure(db, project, tenant)}

    try:
        result = await _evaluate_project_coherence(
            CoherenceEvaluateRequest(project_id=project, analysis_id=None, clauses=None, low_budget_mode=True, include_rag_similarity=False),
            include_diagnostics=True, db=db, current_user=SimpleNamespace(tenant_id=tenant, id=None),
            flags_service=None, approval_metadata=metadata,
        )
    except HTTPException as exc:
        if exc.status_code != 404 or exc.detail != "No document clauses found. Please upload and parse documents first.":
            raise
        reason, missing, version, count = "no_document_clauses", None, None, 0
    else:
        if result.overall_score is not None:
            return
        reason, missing = result.score_reason or NOT_EVALUATED, result.score_missing_dimensions
        version, count = result.score_version, len(result.alerts)
    await record_withheld_evaluation(
        db, project_id=project, tenant_id=tenant, actor_user_id=None, reason=reason,
        missing_dimensions=missing, score_version=version, alert_count=count,
        approval_metadata=metadata,
    )


async def run_evaluation(db: AsyncSession, project: UUID, tenant: UUID, approval: ApprovedRevision) -> str:
    # Serialize ALL approval revisions of a project, not just duplicate deliveries.
    # This lock stays held through the caller's commit of Score and alerts.
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:mirror_key))"),
                     {"mirror_key": f"coherence-alerts:{tenant}:{project}"})
    if await latest_approval(db, project, tenant) != approval:
        return "superseded"
    scored, withheld = await load_outcome(db, project, tenant, approval)
    if scored is not None or withheld is not None:
        return "already_evaluated"
    await evaluate(db, project, tenant, approval)
    if await latest_approval(db, project, tenant) != approval:
        await db.rollback()
        return "superseded"
    return "completed"
