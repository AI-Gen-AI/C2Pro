"""Read-only, tenant/project-scoped context for the public failure projection."""

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import bindparam, case, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from src.documents.adapters.persistence.models import DocumentORM, DocumentProcessingOperationORM
from src.documents.application.dtos import FailureCode, ProcessingFailure, document_lifecycle_status
from src.documents.application.processing_failure import FailureContext, public_processing_failure
from src.documents.domain.models import DocumentStatus, DocumentType
from src.modules.hitl.adapters.persistence.models import ReviewItemORM
from src.modules.hitl.domain.entities import ReviewStatus

PENDING_REVIEW_STATUSES = (
    ReviewStatus.PENDING_REVIEW_REQUIRED,
    ReviewStatus.PENDING_REVIEW_CONDITIONAL,
    ReviewStatus.ESCALATED,
)

_DURABLE_FAILURE_OUTCOMES = (
    "ingestion_failed",
    "analysis_time_limit",
    "analysis_failed",
    "fail_retryable",
    "incomplete",
    "n4_pilot_partial",
    "structured_unassessed",
)

# Same current-revision charge statuses as the reprocess handler. The read is
# advisory; the handler still checks current permission and authority on write.
_FAILURE_CONTEXT = text("""
    SELECT d.id, EXISTS (
        SELECT 1
          FROM public.n4_usage_reservations u
          JOIN public.n4_extraction_runs r
            ON r.tenant_id = u.tenant_id AND r.run_id = u.run_id
          JOIN public.document_revisions dr
            ON dr.tenant_id = r.tenant_id AND dr.document_id = r.document_id
           AND dr.revision_id = r.document_revision_id
         WHERE r.tenant_id = d.tenant_id AND r.project_id = d.project_id
           AND r.document_id = d.id AND dr.valid_to IS NULL
           AND u.status IN ('RESERVED', 'UNKNOWN', 'SETTLED')
    ) AS prior_usage,
    COALESCE(
        (d.upload_status = 'parsed_pending_analysis' AND op.phase = 'COMPLETED')
        OR (op.phase IN ('RUNNING', 'CLAIMED')
            AND op.lease_expires_at > clock_timestamp() AT TIME ZONE 'UTC'), FALSE
    ) AS ineligible_operation,
    CASE WHEN op.outcome IN :failure_outcomes AND op.phase IN ('PENDING', 'FAILED')
         THEN op.updated_at END AS failed_at
      FROM public.documents d
      LEFT JOIN public.document_processing_operations op
        ON op.document_id = d.id AND op.tenant_id = d.tenant_id
     WHERE d.tenant_id = :tenant_id AND d.project_id = :project_id AND d.id IN :document_ids
""").bindparams(
    bindparam("document_ids", expanding=True), bindparam("failure_outcomes", expanding=True)
)


async def read_failure_contexts(
    session: AsyncSession,
    tenant_id: UUID,
    project_id: UUID,
    document_ids: Sequence[UUID],
) -> dict[UUID, FailureContext]:
    if not document_ids:
        return {}
    rows = await session.execute(
        _FAILURE_CONTEXT,
        {
            "tenant_id": tenant_id,
            "project_id": project_id,
            "document_ids": list(document_ids),
            "failure_outcomes": _DURABLE_FAILURE_OUTCOMES,
        },
    )
    contexts = {}
    for doc_id, prior_usage, ineligible_operation, failed_at in rows:
        guard = None
        if prior_usage:
            guard = FailureCode.N4_PRIOR_RUN_RECONCILIATION_REQUIRED
        elif ineligible_operation:
            guard = FailureCode.RETRY_UNAVAILABLE
        contexts[doc_id] = FailureContext(retry_guard=guard, failed_at=failed_at)
    return contexts


async def read_latest_project_failure(
    session: AsyncSession,
    tenant_id: UUID,
    project_id: UUID,
) -> tuple[UUID, ProcessingFailure] | None:
    doc = DocumentORM
    op = DocumentProcessingOperationORM
    failure_date = func.coalesce(
        case(
            (
                (op.outcome.in_(_DURABLE_FAILURE_OUTCOMES)) & op.phase.in_(("PENDING", "FAILED")),
                op.updated_at,
            )
        ),
        doc.updated_at,
    )
    pending_review = (
        select(ReviewItemORM.item_id)
        .where(
            ReviewItemORM.tenant_id == doc.tenant_id,
            ReviewItemORM.document_id == doc.id,
            ReviewItemORM.current_status.in_(PENDING_REVIEW_STATUSES),
        )
        .exists()
    )
    result = await session.execute(
        select(doc)
        .outerjoin(op, (op.document_id == doc.id) & (op.tenant_id == doc.tenant_id))
        .where(
            doc.tenant_id == tenant_id,
            doc.project_id == project_id,
            doc.document_type != DocumentType.WBS,
            (doc.upload_status == DocumentStatus.ERROR)
            | (
                (doc.upload_status == DocumentStatus.PARSED_PENDING_ANALYSIS)
                & doc.document_metadata.contains({"analysis_last_attempt_incomplete": True})
                & ~pending_review
            ),
        )
        .order_by(failure_date.desc(), doc.id.desc())
        .limit(1)
    )
    candidate = result.scalars().first()
    if candidate is None:
        return None
    lifecycle = document_lifecycle_status(candidate.upload_status, analysis_attempt_failed=True)
    contexts = await read_failure_contexts(session, tenant_id, project_id, [candidate.id])
    metadata = candidate.document_metadata or {}
    blocker_code = metadata.get("analysis_blocker_code")
    if (
        metadata.get("analysis_last_attempt_incomplete") is True
        and not blocker_code
        and candidate.id
        in await read_missing_n4_cap_ids(session, tenant_id, project_id, [candidate.id])
    ):
        blocker_code = "N4_BUDGET_NOT_CONFIGURED"
    failure = public_processing_failure(
        candidate,
        lifecycle,
        blocker_code=blocker_code,
        context=contexts.get(candidate.id, FailureContext()),
    )
    return (candidate.id, failure) if failure else None


async def read_missing_n4_cap_ids(
    session: AsyncSession,
    tenant_id: UUID,
    project_id: UUID,
    document_ids: Sequence[UUID],
) -> set[UUID]:
    if not document_ids:
        return set()
    absent: set[UUID] = set()
    for document_id in document_ids:
        # Only an actual N4 budget-denied run plus missing cap may be
        # labeled "Budget required"; unrelated ERRORs remain unrelated.
        result = await session.scalar(
            text("""
            SELECT EXISTS(
                SELECT 1
                  FROM public.n4_extraction_runs r
                  JOIN public.n4_extraction_windows w
                    ON w.run_id = r.run_id AND w.tenant_id = r.tenant_id
                 WHERE r.tenant_id = CAST(:tenant AS uuid)
                   AND r.project_id = CAST(:project AS uuid)
                   AND r.document_id = CAST(:document AS uuid)
                   AND w.status = 'BLOCKED'
                   AND w.blocked_reason = 'BUDGET_OR_RESERVATION_UNAVAILABLE'
            ) AND (
              NOT EXISTS (
                SELECT 1 FROM public.n4_budget_buckets b
                WHERE b.tenant_id = CAST(:tenant AS uuid)
                  AND b.scope_kind = 'PROJECT'
                  AND b.scope_id = CAST(:project AS uuid)
                  AND b.period_key = to_char(
                    clock_timestamp() AT TIME ZONE 'UTC','YYYY-MM'
                  )
              )
              OR NOT EXISTS (
                SELECT 1 FROM public.n4_budget_buckets b
                WHERE b.tenant_id = CAST(:tenant AS uuid)
                  AND b.scope_kind = 'DOCUMENT'
                  AND b.scope_id = CAST(:document AS uuid)
                  AND b.period_key = to_char(
                    clock_timestamp() AT TIME ZONE 'UTC','YYYY-MM'
                  )
              )
            )
        """),
            {
                "tenant": str(tenant_id),
                "project": str(project_id),
                "document": str(document_id),
            },
        )
        if result is True:
            absent.add(document_id)
    return absent
