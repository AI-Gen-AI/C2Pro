"""ADR-034 request boundaries, reusing tenant-scoped alert/HITL endpoints."""
from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.alerts.application.dtos import (
    AlertResponse,
    SelectiveDecisionCounts,
    SelectiveReviewSummary,
)
from src.analysis.adapters.persistence.models import Alert, DocumentArtifactORM
from src.analysis.application.selective_review import _load_alert, _load_candidate, decide_finding
from src.analysis.domain.selective_review import (
    AUTO_C2PRO,
    CANDIDATE,
    HUMAN,
    PROJECTION,
    acceptance_source,
    candidate_items,
    marker,
    risk_hash,
)
from src.analysis.domain.selective_review import alert_id as expected_alert_id
from src.analysis.domain.trust import (
    CandidateBinding,
    StaleCandidateError,
    TrustState,
    artifact_digest,
)
from src.core.auth.models import User
from src.modules.hitl.application.finding_review_authorization import (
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
    stored = (marker(result.alert_metadata or {}) or {}).get("decision") or {}
    await _dispatch_after_commit(session, tenant=tenant, project=row.project_id,
                                 confirmed=bool(stored.get("projection_advanced")) and not replayed
                                 and not result.alert_metadata.get("coverage_notice"))
    return response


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
        items = candidate_items(candidate.payload)
        for ordinal in meta["ordinals"]:
            risk = items[ordinal]
            digest = risk_hash(risk)
            alert = await _load_alert(session, tenant, review["project_id"], revision, digest)
            alert_meta = marker(alert.alert_metadata or {}) if alert is not None else None
            if (
                alert is None or alert_meta is None
                or alert.id != expected_alert_id(tenant, revision, digest)
                or alert_meta.get("binding") != binding.as_json()
                or alert_meta.get("finding_hash") != digest
                or alert_meta.get("ordinal") != ordinal
                or alert.alert_metadata.get("finding_hash") != digest
                or alert.alert_metadata.get("hitl_review_row_id") != str(review["id"])
            ):
                raise StaleCandidateError("SELECTIVE_ALERT_STALE")
            raw = alert_meta.get("decision")
            decision = FindingDecisionRecord(
                event_id=UUID(raw["event_id"]), ledger_revision=int(raw["ledger_revision"]), action=raw["action"],
                reason=raw.get("reason"), proposed_text=None, reviewer_id=raw["actor"],
                recorded_at=datetime.fromisoformat(raw["at"]),
            ) if raw else None
            source = risk_source_item_id(risk)
            finding_id = artifact_digest({"binding": binding.as_json(), "ordinal": ordinal, "source_item_id": source})
            findings.append(ReviewFinding(
                ordinal, source, finding_id, _project(risk), decision, [decision] if decision else [],
                alert_id=alert.id, finding_hash=digest,
            ))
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
    """One current PROPOSED summary per (document, revision).

    The existing unique proposed-document index prevents multiple candidates
    for the same document. Never pick a project-wide latest alert or infer coverage.
    """
    from src.analysis.domain.selective_review import (
        KEY,
        SCHEMA,
        coverage_fields,
        coverage_page_count,
        global_coverage_status,
        section_coverage_fields,
        unexamined_controls,
    )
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
        ).order_by(DocumentArtifactORM.document_id, DocumentArtifactORM.document_revision_id)
    )).all()
    summaries = []
    for row in rows:
        if row.document_revision_id is None or artifact_digest(row.payload) != row.artifact_hash:
            continue
        summaries.append(SelectiveReviewSummary(
            document_id=row.document_id, document_revision_id=row.document_revision_id,
            finding_count=len(row.payload["extracted_risks"]),
            counts=await _decision_counts(session, tenant=tenant, project=project, candidate=row),
            control_coverage=coverage_fields(row.payload.get("n4_review_diagnostics")),
            coverage_status=global_coverage_status(row.payload.get("n4_review_diagnostics")),
            page_count=coverage_page_count(row.payload.get("n4_review_diagnostics")),
            section_coverage=section_coverage_fields(row.payload.get("n4_review_diagnostics")) or None,
            unexamined_controls=unexamined_controls(row.payload.get("n4_review_diagnostics")) or None,
        ))
    return summaries


async def _alerts_by_id(
    session: AsyncSession, *, tenant: UUID, project: UUID, ids: list[UUID],
) -> list[Alert]:
    if not ids:
        return []
    return list((await session.scalars(
        select(Alert).where(Alert.tenant_id == tenant, Alert.project_id == project, Alert.id.in_(ids))
    )).all())


async def _decision_counts(
    session: AsyncSession, *, tenant: UUID, project: UUID, candidate: DocumentArtifactORM,
) -> SelectiveDecisionCounts:
    """Enmienda 1: confirmed_human / accepted_auto / dismissed / pending_decision."""
    revision = candidate.document_revision_id
    risks = candidate_items(candidate.payload)
    ids = [expected_alert_id(tenant, revision, risk_hash(risk)) for risk in risks] if revision else []
    by_id = {a.id: a for a in await _alerts_by_id(session, tenant=tenant, project=project, ids=ids)}
    counts = SelectiveDecisionCounts()
    for alert_id in ids:
        alert = by_id.get(alert_id)
        decision = (marker(alert.alert_metadata or {}) or {}).get("decision") if alert is not None else None
        if not decision:
            counts.pending_decision += 1
        elif decision.get("action") == "DISMISSED":
            counts.dismissed += 1
        elif acceptance_source(decision) == AUTO_C2PRO:
            counts.accepted_auto += 1
        elif acceptance_source(decision) == HUMAN:
            counts.confirmed_human += 1
        else:
            counts.pending_decision += 1
    return counts


async def count_auto_accepted_in_trusted(session: AsyncSession, *, tenant: UUID, project: UUID) -> int:
    """Auto-accepted findings still in the trusted projection and not yet confirmed by a human.

    Coherence/Health read that projection, so a non-zero count means their result
    must say "incluye hallazgos aceptados por C2Pro".
    """
    from src.analysis.domain.selective_review import AUTO_ACCEPT_ACTOR, KEY

    projections = (await session.scalars(
        select(DocumentArtifactORM).where(
            DocumentArtifactORM.tenant_id == tenant, DocumentArtifactORM.project_id == project,
            DocumentArtifactORM.lifecycle_status == "active",
            DocumentArtifactORM.trust_state == TrustState.TRUSTED.value,
            DocumentArtifactORM.payload[KEY]["kind"].astext == PROJECTION,
        )
    )).all()
    ids = [
        expected_alert_id(tenant, row.document_revision_id, str(entry["finding_hash"]))
        for row in projections if row.document_revision_id is not None
        for entry in (row.payload.get(KEY) or {}).get("confirmations", [])
        if entry.get("actor") == AUTO_ACCEPT_ACTOR
    ]
    alerts = await _alerts_by_id(session, tenant=tenant, project=project, ids=ids)
    return sum(
        1 for alert in alerts
        if acceptance_source((marker(alert.alert_metadata or {}) or {}).get("decision")) == AUTO_C2PRO
    )
