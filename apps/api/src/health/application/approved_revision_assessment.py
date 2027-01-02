"""Health assessment of the approved revision, computed once per approval (no AI, no spend).

Before this module the single-document assessment reached Health only as a by-product of N8
(``analyses.result_json``). A path that never runs N8 (the N4-only pilot), an N8 that degraded,
or a later ProjectGraph snapshot left ``single_document_coverage = None`` and the Health tab
said "no assessment" for a contract the user had just approved.

The assessment is deterministic: the real ``CategoryRouter`` over the approved revision's
persisted clauses (``assess_single_document_coverage``). It is enqueued after the approval
(like A17) and re-enqueued by the Health GET when it is missing; the GET never computes it.

Idempotency key: ``(project_id, approved_revision_id)``. The newest snapshot carries
``counts[health_approved_revision_id]``; a writer that carries the coverage forward carries the
key with it, a writer that drops the coverage drops the key, so the next delivery re-assesses.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID, uuid4

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.coherence.application.approved_evaluation import ApprovedRevision
from src.core.tenants.types import TenantId, require_tenant_id
from src.health.application.health_engine import assemble_health_vector
from src.health.application.single_document_coverage import assess_single_document_coverage
from src.health.domain.analysis_assessment import HEALTH_METHOD_CLAUSE_V2
from src.health.domain.health_vector import (
    HealthBand,
    HealthDimension,
    HealthNullReason,
    HealthSignal,
    HealthVector,
)
from src.health.domain.single_document_coverage import EvidenceGranularity
from src.temporal.adapters.persistence.project_snapshot_repository import (
    SqlAlchemyProjectSnapshotRepository,
)
from src.temporal.domain.project_snapshot import ProjectSnapshot, SnapshotTrigger

logger = structlog.get_logger()

ASSESSED_REVISION_KEY = "health_approved_revision_id"
UNAVAILABLE_REASON_KEY = "health_assessment_unavailable_reason"

REASON_NOT_A_CONTRACT = "document_type_is_not_segmented"
REASON_NO_CLAUSES = "approved_revision_has_no_persisted_clauses"
REASON_STALE_CLAUSES = "persisted_clauses_not_bound_to_approved_revision"

# Same advisory lock as ``snapshot_tasks``: snapshots of one project are a totally ordered
# read model ("latest" wins), so this writer must not interleave with the snapshot writer.
_PROJECT_SNAPSHOT_LOCK = text(
    "SELECT pg_advisory_xact_lock(hashtextextended('project_snapshot_project:' || cast(:project_id as text), 0))"
)
#: La última aprobación del proyecto, pero solo si es de un contrato. La cobertura que
#: publica Health es la de un contrato segmentado; una especificación aprobada después no
#: la sustituye ni la deja sin efecto, y tampoco puede borrarla.
_LATEST_CONTRACT_APPROVAL = text("""
SELECT a.document_revision_id, a.artifact_id
FROM public.review_items r
JOIN public.resume_operations o ON o.review_row_id = r.id AND o.tenant_id = r.tenant_id
 AND o.project_id = r.project_id AND o.document_id = r.document_id
JOIN public.document_artifacts a
 ON a.tenant_id = r.tenant_id AND a.project_id = r.project_id AND a.document_id = r.document_id
 AND cast(a.artifact_id as text) = r.review_metadata -> 'candidate_binding' ->> 'artifact_id'
 AND cast(a.artifact_version as text) = r.review_metadata -> 'candidate_binding' ->> 'artifact_version'
 AND a.artifact_hash = r.review_metadata -> 'candidate_binding' ->> 'artifact_hash'
JOIN public.documents d
 ON d.id = a.document_id AND d.tenant_id = a.tenant_id AND d.project_id = a.project_id
WHERE r.tenant_id = :tenant AND r.project_id = :project
 AND r.current_status = 'APPROVED' AND r.approved_at IS NOT NULL
 AND o.phase = 'FINALIZED_APPROVED'
 AND a.trust_state = 'trusted' AND a.lifecycle_status = 'active'
 AND a.document_revision_id IS NOT NULL
 AND d.document_type::text = 'contract'
ORDER BY o.updated_at DESC, o.id DESC
LIMIT 1
""")


async def latest_contract_approval(
    db: AsyncSession, project: UUID, tenant: UUID
) -> ApprovedRevision | None:
    """The newest approval that is a contract, which is the one Health assesses.

    ``latest_approval`` answers "what was approved last", and an approved specification is a
    legitimate answer that carries no segmented clauses. Using it here meant that approving a
    specification after a contract wiped the contract's coverage.
    """
    row = (
        await db.execute(_LATEST_CONTRACT_APPROVAL, {"project": project, "tenant": tenant})
    ).first()
    return ApprovedRevision(*row) if row is not None else None


_APPROVED_DOCUMENT = text(
    "SELECT d.id, d.document_type::text FROM public.document_artifacts a "
    "JOIN public.documents d ON d.id = a.document_id AND d.tenant_id = a.tenant_id "
    "WHERE a.artifact_id = :artifact AND a.tenant_id = :tenant"
)


def _unknown_signal(dimension: HealthDimension, reason: str) -> HealthSignal:
    return HealthSignal(
        dimension=dimension,
        score=None,
        band=HealthBand.UNKNOWN,
        confidence=0.0,
        missing_data=[reason],
        null_reason=HealthNullReason.INSUFFICIENT_EVIDENCE,
    )


def insufficient_data_vector(project_id: UUID, tenant_id: TenantId) -> HealthVector:
    """Honest "nothing evaluated yet" vector: four unknown dimensions, no coverage."""
    return assemble_health_vector(
        project_id,
        tenant_id,
        signals=[
            _unknown_signal(dimension, "no health snapshot available")
            for dimension in (
                HealthDimension.CONTRACT,
                HealthDimension.RISK,
                HealthDimension.DOCUMENTATION,
                HealthDimension.GOVERNANCE,
            )
        ],
        prior_composite=None,
    )


def is_assessed(snapshot: ProjectSnapshot | None, approval: ApprovedRevision) -> bool:
    return snapshot is not None and snapshot.counts.get(ASSESSED_REVISION_KEY) == str(
        approval.revision_id
    )


async def _clauses_for(
    db: AsyncSession, tenant: UUID, approval: ApprovedRevision
) -> tuple[UUID | None, tuple[object, ...], str | None]:
    """The approved revision's persisted clauses, or an honest reason there are none."""
    from src.analysis.adapters.graph.clause_evidence_loader import load_persisted_clause_evidence
    from src.analysis.application.clause_evidence import (
        StaleClauseEvidenceError,
        to_coherence_clauses,
    )

    row = (
        await db.execute(_APPROVED_DOCUMENT, {"artifact": approval.artifact_id, "tenant": tenant})
    ).first()
    if row is None:
        return None, (), REASON_NO_CLAUSES
    document_id, document_type = row
    if document_type != "contract":
        return document_id, (), REASON_NOT_A_CONTRACT
    try:
        persisted = await load_persisted_clause_evidence(
            tenant, document_id, revision_id=approval.revision_id
        )
    except StaleClauseEvidenceError:
        return document_id, (), REASON_STALE_CLAUSES
    if not persisted:
        return document_id, (), REASON_NO_CLAUSES
    return document_id, to_coherence_clauses(persisted, doc_type="contract"), None


async def run_assessment(
    db: AsyncSession, project: UUID, tenant: UUID, approval: ApprovedRevision
) -> str:
    """Assess the newest approved contract, once per approved revision.

    ``approval`` is the delivery that woke the worker, not necessarily the target: a later
    approval of a specification leaves the contract's coverage in force, so the target is the
    newest approved *contract*. A delivery for anything else is superseded and writes nothing.
    """
    await db.execute(_PROJECT_SNAPSHOT_LOCK, {"project_id": str(project)})
    target = await latest_contract_approval(db, project, tenant)
    if target is None:
        # No approved contract: there is no segmented document to assess, and nothing to erase.
        return "no_approved_contract"
    if target != approval:
        return "superseded"
    snapshots = SqlAlchemyProjectSnapshotRepository(db)
    scoped = require_tenant_id(tenant)
    latest = await snapshots.latest(project, scoped)
    if is_assessed(latest, target):
        return "already_assessed"

    document_id, clauses, reason = await _clauses_for(db, tenant, target)
    base = (
        HealthVector.model_validate(latest.health_vector)
        if latest is not None
        else insufficient_data_vector(project, scoped)
    )
    if reason is None:
        coverage = assess_single_document_coverage(
            clauses,  # type: ignore[arg-type]
            [],  # no findings are invented: only structural evidence of the clauses
            document_id=document_id,
            granularity=EvidenceGranularity.CLAUSE,
        )
        update: dict[str, object] = {
            "single_document_coverage": coverage,
            "single_document_evidence_granularity": EvidenceGranularity.CLAUSE,
            "single_document_classification_method_version": HEALTH_METHOD_CLAUSE_V2,
        }
    else:  # unavailable is stated; an older coverage must never pass as the approved one
        update = {
            "single_document_coverage": None,
            "single_document_evidence_granularity": None,
            "single_document_classification_method_version": None,
        }
    now = datetime.now(UTC).replace(tzinfo=None)
    vector = base.model_copy(update={**update, "computed_at": now})
    counts = {
        key: value
        for key, value in (latest.counts if latest else {}).items()
        if key != UNAVAILABLE_REASON_KEY
    }
    counts[ASSESSED_REVISION_KEY] = str(target.revision_id)
    if reason is not None:
        counts[UNAVAILABLE_REASON_KEY] = reason
    await snapshots.append_snapshot(
        ProjectSnapshot(
            snapshot_id=uuid4(),
            project_id=project,
            tenant_id=tenant,
            captured_at=now,
            trigger=SnapshotTrigger.GRAPH_COMPLETED,
            health_vector=vector.model_dump(mode="json"),
            coherence_subscore=latest.coherence_subscore if latest else None,
            counts=counts,
            totals=latest.totals if latest else {},
            source_event_id=None,
            created_at=now,
        )
    )
    return "completed"


def enqueue(project: UUID, tenant: UUID, approval: ApprovedRevision) -> None:
    """Best effort; the committed approval itself is the recovery source."""
    try:
        from src.core.tasks.approved_health_assessment import assess_approved_revision

        assess_approved_revision.apply_async(
            kwargs={
                "project_id": str(project),
                "tenant_id": str(tenant),
                "approved_revision_id": str(approval.revision_id),
                "artifact_id": str(approval.artifact_id),
            },
            retry=False,
        )
    except Exception:  # noqa: BLE001 - Health must stay readable when the broker is down
        logger.warning("health_assessment_enqueue_failed", project_id=str(project), exc_info=True)


def carries_coverage(snapshot: ProjectSnapshot | None) -> bool:
    """True when the snapshot holds a single-document coverage that a caller could present."""
    if snapshot is None:
        return False
    vector = snapshot.health_vector if isinstance(snapshot.health_vector, dict) else {}
    return vector.get("single_document_coverage") is not None


async def enqueue_if_pending(
    project: UUID, tenant: UUID, latest: ProjectSnapshot | None
) -> bool:
    """Called by the Health GET: read the approval, enqueue when it is not assessed.

    Returns True when the coverage in ``latest`` belongs to a superseded approval, so the caller does
    not present it as current. A dispatch failure does not change that answer: the read endpoint never
    fails because of recovery, and it never shows an older revision's coverage as current because the
    broker is unavailable. An unreadable approval is treated the same way: its currency cannot be
    proven, so a coverage already in the snapshot is not presented as current either.
    """
    from src.core.database import get_session_with_tenant

    try:
        async with get_session_with_tenant(tenant) as db:
            approval = await latest_contract_approval(db, project, tenant)
    except Exception:  # noqa: BLE001 - a read endpoint never fails because of recovery
        logger.warning(
            "health_assessment_approval_read_failed", project_id=str(project), exc_info=True
        )
        # The approval could not be read, so no coverage in the snapshot can be proven current: it is
        # not presented. Everything else in Health is returned untouched.
        return carries_coverage(latest)
    if approval is None or is_assessed(latest, approval):
        return False
    superseded = carries_coverage(latest)
    try:
        enqueue(project, tenant, approval)
    except Exception:  # noqa: BLE001 - the answer still holds without the dispatch
        logger.warning("health_assessment_dispatch_failed", project_id=str(project), exc_info=True)
    return superseded


async def enqueue_after_approval(project: UUID, tenant: UUID, artifact: UUID) -> None:
    from src.core.database import get_session_with_tenant

    try:
        async with get_session_with_tenant(tenant) as db:
            approval = await latest_contract_approval(db, project, tenant)
        if approval is not None and approval.artifact_id == artifact:
            enqueue(project, tenant, approval)
    except Exception:  # noqa: BLE001
        logger.warning("health_post_approval_dispatch_failed", project_id=str(project), exc_info=True)


__all__ = [
    "ASSESSED_REVISION_KEY",
    "carries_coverage",
    "enqueue_after_approval",
    "enqueue_if_pending",
    "insufficient_data_vector",
    "is_assessed",
    "latest_contract_approval",
    "run_assessment",
]
