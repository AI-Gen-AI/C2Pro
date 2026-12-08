"""ADR-034 request boundaries, reusing tenant-scoped alert/HITL endpoints."""
from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.alerts.application.dtos import AlertResponse, SelectiveReviewSummary
from src.analysis.adapters.persistence.models import Alert, DocumentArtifactORM
from src.analysis.application.selective_review import _load_alert, _load_candidate, decide_finding
from src.analysis.domain.selective_review import CANDIDATE, marker, risk_hash
from src.analysis.domain.selective_review import alert_id as expected_alert_id
from src.analysis.domain.trust import (
    CandidateBinding,
    StaleCandidateError,
    TrustState,
    artifact_digest,
)
from src.core.auth.models import User
from src.modules.hitl.adapters.persistence.finding_decision_writer import (
    FindingDecisionIdentityError,
    FindingDecisionWriteReceipt,
)
from src.modules.hitl.adapters.persistence.models import ReviewItemORM
from src.modules.hitl.application.finding_review_authorization import (
    FindingDecisionSubmission,
    authorize_finding_reviewer,
)
from src.modules.hitl.application.project_review_authorization import (
    ProjectCapability,
    ProjectReviewAuthorizer,
)
from src.modules.hitl.domain.finding_source_membership import risk_source_item_id

if TYPE_CHECKING:
    from src.modules.hitl.application.review_findings_view import ReviewFindingsView


def _binding(raw: object) -> CandidateBinding:
    result = CandidateBinding.from_json(raw)
    if result is None:
        raise StaleCandidateError("SELECTIVE_BINDING_INVALID")
    return result


async def authorize_decision(
    session: AsyncSession, *, tenant: UUID, actor: UUID, project: UUID, action: str,
) -> None:
    user = await session.scalar(select(User).where(User.id == actor, User.tenant_id == tenant).with_for_update(read=True))
    authorize_finding_reviewer(user, tenant_id=tenant)
    auth = ProjectReviewAuthorizer(session)
    await auth.require(tenant_id=tenant, user_id=actor, project_id=project, capability=ProjectCapability.REVIEW_FINDING, lock=True)
    if action == "CONFIRMED":
        await auth.require(tenant_id=tenant, user_id=actor, project_id=project, capability=ProjectCapability.APPROVE_CANDIDATE, lock=True)


async def _dispatch_after_commit(session: AsyncSession, *, tenant: UUID, project: UUID, confirmed: bool) -> None:
    await session.commit()
    if not confirmed:
        return
    try:
        from src.core.tasks.project_graph_tasks import enqueue_project_graph

        await enqueue_project_graph(project_id=project, tenant_id=tenant)
    except Exception as exc:
        # The projection obligation already committed, so the existing sweep
        # can recover the dispatch. No contract or SQL error is logged.
        import structlog

        structlog.get_logger().warning("selective_projection_dispatch_failed", error_type=type(exc).__name__)


async def review_alert_if_selective(
    session: AsyncSession, *, alert_id: UUID, tenant: UUID, user_id: UUID, decision: str, comment: str,
) -> AlertResponse | None:
    """Return None only for a genuinely non-ADR-034 alert."""
    from src.alerts.adapters.persistence.alert_repository import SqlAlchemyAlertRepository
    from src.alerts.application.mappers import AlertMapper

    row = await session.scalar(select(Alert).where(Alert.id == alert_id, Alert.tenant_id == tenant))
    meta = marker(row.alert_metadata or {}) if row is not None else None
    if row is None or meta is None:
        return None
    if meta.get("kind") != CANDIDATE:
        raise StaleCandidateError("SELECTIVE_ALERT_KIND_INVALID")
    binding = _binding(meta.get("binding"))
    if expected_alert_id(tenant, UUID(row.alert_metadata["document_revision_id"]), str(meta["finding_hash"])) != alert_id:
        raise StaleCandidateError("SELECTIVE_ALERT_IDENTITY_CONFLICT")
    action = {"approve": "CONFIRMED", "reject": "DISMISSED"}.get(decision)
    if action is None:
        raise StaleCandidateError("SELECTIVE_DECISION_INVALID")
    result, replayed = await decide_finding(
        session, tenant=tenant, project=row.project_id, binding=binding,
        ordinal=int(meta["ordinal"]), finding_hash=str(meta["finding_hash"]),
        actor=user_id, action=action, reason=comment.strip() or None,
    )
    response = AlertMapper.to_response(SqlAlchemyAlertRepository(session)._to_domain(result), tenant)
    await _dispatch_after_commit(session, tenant=tenant, project=row.project_id,
                                 confirmed=action == "CONFIRMED" and not replayed)
    return response


async def record_gate_if_selective(
    session: AsyncSession, *, tenant: UUID, actor: UUID, review_row_id: UUID,
    submission: FindingDecisionSubmission,
) -> FindingDecisionWriteReceipt | None:
    """Exact candidate membership; no legacy whole-candidate resume."""
    row = await session.scalar(
        select(ReviewItemORM).where(ReviewItemORM.id == review_row_id, ReviewItemORM.tenant_id == tenant)
    )
    meta = marker(row.review_metadata or {}) if row is not None else None
    if row is None or meta is None or meta.get("kind") != "gate":
        return None
    try:
        binding = _binding(row.review_metadata.get("candidate_binding"))
        if (
            row.project_id is None
            or binding.artifact_id != submission.artifact_id
            or binding.artifact_hash != submission.artifact_hash
            or binding.artifact_version != submission.artifact_version
            or row.lineage_generation != submission.generation
            or row.lineage_fencing_token != submission.fencing_token
            or submission.ordinal not in meta.get("ordinals", [])
            or submission.classification is not None
            or submission.proposed_text is not None
        ):
            raise StaleCandidateError("SELECTIVE_REVIEW_PIN_MISMATCH")
        source = submission.source_item_id
        if not source.startswith("risk-sha256:"):
            raise StaleCandidateError("SELECTIVE_FINDING_MEMBERSHIP_MISMATCH")
        result, replayed = await decide_finding(
            session, tenant=tenant, project=row.project_id, binding=binding,
            ordinal=submission.ordinal, finding_hash=source.removeprefix("risk-sha256:"),
            actor=actor, action=submission.action.value, reason=(submission.reason or "").strip() or None,
            review_row_id=review_row_id, expected_ledger_revision=submission.expected_ledger_revision,
            idempotency_key=submission.idempotency_key, expected_revision=submission.document_revision_id,
        )
        decision = result.alert_metadata["selective_review"]["decision"]
        receipt = FindingDecisionWriteReceipt(UUID(decision["event_id"]), int(decision["ledger_revision"]), replayed, True)
        await _dispatch_after_commit(session, tenant=tenant, project=row.project_id,
                                     confirmed=submission.action.value == "CONFIRMED" and not replayed)
        return receipt
    except StaleCandidateError as exc:
        raise FindingDecisionIdentityError(str(exc)) from None


async def read_gate(
    session: AsyncSession, *, tenant: UUID, actor: UUID, review: Mapping[str, Any],
) -> ReviewFindingsView:
    from src.modules.hitl.application.review_findings_view import (
        FindingDecisionRecord,
        ReviewFinding,
        ReviewFindingsUnavailable,
        ReviewFindingsView,
        _project,
    )

    metadata = review["review_metadata"]
    meta = marker(metadata)
    if meta is None or meta.get("kind") != "gate":
        raise ReviewFindingsUnavailable("selective gate missing")
    try:
        binding = _binding(metadata.get("candidate_binding"))
        candidate = await _load_candidate(session, tenant, review["project_id"], binding)
        revision = candidate.document_revision_id
        if revision is None:
            raise StaleCandidateError("SELECTIVE_REVISION_MISSING")
        findings = []
        for ordinal in meta["ordinals"]:
            risk = candidate.payload["extracted_risks"][ordinal]
            digest = risk_hash(risk)
            alert = await _load_alert(session, tenant, review["project_id"], revision, digest)
            alert_meta = marker(alert.alert_metadata or {}) if alert is not None else None
            if alert_meta is None or alert_meta.get("binding") != binding.as_json():
                raise StaleCandidateError("SELECTIVE_ALERT_STALE")
            raw = alert_meta.get("decision")
            decision = FindingDecisionRecord(
                event_id=UUID(raw["event_id"]), ledger_revision=int(raw["ledger_revision"]), action=raw["action"],
                reason=raw.get("reason"), proposed_text=None, reviewer_id=raw["actor"],
                recorded_at=datetime.fromisoformat(raw["at"]),
            ) if raw else None
            source = risk_source_item_id(risk)
            finding_id = artifact_digest({"binding": binding.as_json(), "ordinal": ordinal, "source_item_id": source})
            findings.append(ReviewFinding(ordinal, source, finding_id, _project(risk), decision, [decision] if decision else []))
        capabilities = await ProjectReviewAuthorizer(session).capabilities(
            tenant_id=tenant, user_id=actor, project_id=review["project_id"],
        )
        return ReviewFindingsView(
            review_row_id=review["id"], artifact_id=binding.artifact_id,
            artifact_version=binding.artifact_version, artifact_hash=binding.artifact_hash,
            document_revision_id=revision, generation=review["lineage_generation"],
            fencing_token=review["lineage_fencing_token"], ledger_revision=int(meta.get("ledger_revision", 0)),
            findings=findings, capabilities=capabilities, selective=True,
        )
    except StaleCandidateError as exc:
        raise ReviewFindingsUnavailable(str(exc)) from None


async def list_selective_review_summaries(
    session: AsyncSession, *, tenant: UUID, project: UUID,
) -> list[SelectiveReviewSummary]:
    """Current-revision coverage from persisted, unmodified N4 diagnostics."""
    from src.analysis.domain.selective_review import KEY, SCHEMA, coverage_fields
    from src.temporal.adapters.persistence.models import DocumentRevisionORM

    rows = (await session.scalars(
        select(DocumentArtifactORM).join(
            DocumentRevisionORM,
            DocumentRevisionORM.revision_id == DocumentArtifactORM.document_revision_id,
        ).where(
            DocumentArtifactORM.tenant_id == tenant,
            DocumentArtifactORM.project_id == project,
            DocumentArtifactORM.lifecycle_status == "active",
            DocumentArtifactORM.trust_state == TrustState.PROPOSED.value,
            DocumentArtifactORM.payload[KEY]["schema"].astext == SCHEMA,
            DocumentArtifactORM.payload[KEY]["kind"].astext == CANDIDATE,
            DocumentRevisionORM.tenant_id == tenant,
            DocumentRevisionORM.project_id == project,
            DocumentRevisionORM.document_id == DocumentArtifactORM.document_id,
            DocumentRevisionORM.valid_to.is_(None),
        ).order_by(DocumentArtifactORM.document_id)
    )).all()
    return [
        SelectiveReviewSummary(
            document_id=row.document_id, document_revision_id=row.document_revision_id,
            finding_count=len(row.payload["extracted_risks"]),
            control_coverage=coverage_fields(row.payload.get("n4_review_diagnostics")),
        )
        for row in rows
        if row.document_revision_id is not None
        and artifact_digest(row.payload) == row.artifact_hash
    ]
