"""ADR-034 persistence and per-finding trust transaction.

The completed review run is a frozen PROPOSED artifact plus provisional
alert rows. A separate exact human decision can create a TRUSTED projection.
No provider call, migration, or whole-candidate promotion is permitted here.
"""
from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.analysis.adapters.graph.document_artifact_builder import build_document_artifact
from src.analysis.adapters.persistence.document_artifact_repository import (
    SqlAlchemyDocumentArtifactRepository,
)
from src.analysis.adapters.persistence.models import Alert, Analysis, DocumentArtifactORM
from src.analysis.application.trusted_materialization import (
    _bind_risk_alert_sources,
    lock_document,
    lock_project,
)
from src.analysis.domain.enums import AlertStatus, AlertType, AnalysisStatus, AnalysisType
from src.analysis.domain.selective_review import (
    AUTO_ACCEPT_ACTOR,
    AUTO_C2PRO,
    CANDIDATE,
    HUMAN,
    KEY,
    REVIEW_MODE,
    SCHEMA,
    acceptance_source,
    alert_id,
    auto_accept_enabled,
    candidate_binding,
    candidate_items,
    coverage_fields,
    enabled,
    is_coverage_notice,
    marker,
    proposal_metadata,
    requires_review,
    risk_hash,
    section_coverage_fields,
)
from src.analysis.domain.trust import (
    CandidateBinding,
    StaleCandidateError,
    TrustState,
    artifact_digest,
)
from src.coherence.alert_generator import AlertGenerator
from src.core.approval import ApprovalStatus
from src.core.database import get_session_with_tenant
from src.core.processing_authority import current_authority, fence_current
from src.core.tenants.types import require_tenant_id
from src.modules.hitl.adapters.persistence.models import ReviewItemORM
from src.modules.hitl.domain.entities import ImpactLevel, ReviewStatus
from src.temporal.adapters.persistence.models import DocumentRevisionORM, ProjectEventORM

_PENDING = (
    ReviewStatus.PENDING_REVIEW_REQUIRED,
    ReviewStatus.PENDING_REVIEW_CONDITIONAL,
    ReviewStatus.ESCALATED,
)


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


async def _lock_scope(session: AsyncSession, tenant: UUID, project: UUID, document: UUID) -> None:
    if not await lock_document(session, tenant_id=tenant, document_id=document):
        raise StaleCandidateError("SELECTIVE_DOCUMENT_UNAVAILABLE")
    if not await lock_project(session, tenant_id=tenant, project_id=project):
        raise StaleCandidateError("SELECTIVE_PROJECT_UNAVAILABLE")


async def _require_current_revision(
    session: AsyncSession, tenant: UUID, project: UUID, document: UUID, revision: UUID,
) -> None:
    latest = await session.scalar(
        select(DocumentRevisionORM.revision_id).where(
            DocumentRevisionORM.tenant_id == tenant, DocumentRevisionORM.project_id == project,
            DocumentRevisionORM.document_id == document, DocumentRevisionORM.valid_to.is_(None),
        ).order_by(DocumentRevisionORM.rev_no.desc()).limit(1)
    )
    if latest != revision:
        raise StaleCandidateError("SELECTIVE_REVISION_SUPERSEDED")


async def _load_candidate(
    session: AsyncSession, tenant: UUID, project: UUID, binding: CandidateBinding,
) -> DocumentArtifactORM:
    row = await session.scalar(
        select(DocumentArtifactORM).where(
            DocumentArtifactORM.tenant_id == tenant, DocumentArtifactORM.project_id == project,
            DocumentArtifactORM.document_id == binding.document_id,
            DocumentArtifactORM.artifact_id == binding.artifact_id,
            DocumentArtifactORM.artifact_version == binding.artifact_version,
            DocumentArtifactORM.artifact_hash == binding.artifact_hash,
            DocumentArtifactORM.trust_state == TrustState.PROPOSED.value,
            DocumentArtifactORM.lifecycle_status == "active",
        ).with_for_update().execution_options(populate_existing=True)
    )
    meta = marker(row.payload) if row is not None else None
    if row is None or meta is None or meta.get("kind") != CANDIDATE or artifact_digest(row.payload) != binding.artifact_hash:
        raise StaleCandidateError("SELECTIVE_CANDIDATE_STALE")
    if row.document_revision_id is None:
        raise StaleCandidateError("SELECTIVE_REVISION_MISSING")
    await _require_current_revision(session, tenant, project, binding.document_id, row.document_revision_id)
    return row


async def _load_alert(
    session: AsyncSession, tenant: UUID, project: UUID, revision: UUID, finding_hash: str,
) -> Alert | None:
    return cast(Alert | None, await session.scalar(
        select(Alert).where(
            Alert.tenant_id == tenant, Alert.project_id == project,
            Alert.id == alert_id(tenant, revision, finding_hash),
        ).with_for_update().execution_options(populate_existing=True)
    ))


async def _review_for_candidate(
    session: AsyncSession, candidate: DocumentArtifactORM,
) -> ReviewItemORM | None:
    return cast(ReviewItemORM | None, await session.scalar(
        select(ReviewItemORM).where(
            ReviewItemORM.tenant_id == candidate.tenant_id,
            ReviewItemORM.project_id == candidate.project_id,
            ReviewItemORM.document_id == candidate.document_id,
            ReviewItemORM.review_metadata[KEY]["candidate_id"].astext == str(candidate.artifact_id),
        ).with_for_update().execution_options(populate_existing=True)
    ))


def _gate_reason(items: list[dict[str, Any]], ordinals: list[int]) -> str:
    if any(is_coverage_notice(items[n]) for n in ordinals):
        return f"Hay {len(ordinals)} elementos que requieren tu decisión, incluida cobertura no examinada."
    return f"Hay {len(ordinals)} hallazgos que requieren tu decisión (críticos, discrepancias o citas no verificadas)"


async def persist_provisional_run(state: Mapping[str, Any]) -> dict[str, Any]:
    """One transaction, before the legacy N13/N17 whole-document boundary."""
    if not enabled():
        raise StaleCandidateError("SELECTIVE_REVIEW_DISABLED")
    tenant, project, document, revision = (
        UUID(str(state[key])) for key in ("tenant_id", "project_id", "document_id", "document_revision_id")
    )
    run_id = str(UUID(str(state["n4_incremental_run_id"])))
    authority = current_authority()
    if authority is None or (
        authority.tenant_id, authority.document_id, authority.revision_id
    ) != (tenant, document, revision):
        raise StaleCandidateError("SELECTIVE_PROCESSING_AUTHORITY_REQUIRED")
    diagnostic = state.get("n4_review_diagnostics")
    async with get_session_with_tenant(tenant) as session:
        if not await lock_document(session, tenant_id=tenant, document_id=document):
            raise StaleCandidateError("SELECTIVE_DOCUMENT_UNAVAILABLE")
        await fence_current(session)
        if not await lock_project(session, tenant_id=tenant, project_id=project):
            raise StaleCandidateError("SELECTIVE_PROJECT_UNAVAILABLE")
        await _require_current_revision(session, tenant, project, document, revision)
        existing = await session.scalar(
            select(DocumentArtifactORM).where(
                DocumentArtifactORM.tenant_id == tenant, DocumentArtifactORM.project_id == project,
                DocumentArtifactORM.document_id == document, DocumentArtifactORM.document_revision_id == revision,
                DocumentArtifactORM.trust_state == TrustState.PROPOSED.value,
                DocumentArtifactORM.lifecycle_status == "active",
            ).with_for_update()
        )
        existing_meta = marker(existing.payload) if existing is not None else None
        if existing is not None and existing_meta is not None and existing_meta.get("kind") == CANDIDATE:
            if existing_meta.get("run_id") != run_id:
                # A different paid run cannot rebind the same revision's decisions.
                raise StaleCandidateError("SELECTIVE_REVISION_ALREADY_HAS_CANDIDATE")
            if artifact_digest(existing.payload) != existing.artifact_hash:
                raise StaleCandidateError("SELECTIVE_CANDIDATE_HASH_MISMATCH")
            # A replay can lose the transient diagnostic; never invent it.
            candidate = existing
        else:
            if not isinstance(diagnostic, dict) or diagnostic.get("engine") != "review_global_v1" or diagnostic.get("run_id") != run_id:
                raise StaleCandidateError("SELECTIVE_DIAGNOSTIC_REQUIRED")
            artifact = build_document_artifact(state).model_copy(update={
                KEY: {"schema": SCHEMA, "kind": CANDIDATE, "run_id": run_id},
            })
            candidate = await SqlAlchemyDocumentArtifactRepository(session).save_selective_candidate(
                artifact, project_id=project, tenant_id=require_tenant_id(tenant),
            )
        binding = candidate_binding(candidate)
        risks = candidate_items(candidate.payload)
        hashes = [risk_hash(risk) for risk in risks]
        if len(set(hashes)) != len(hashes):
            raise StaleCandidateError("SELECTIVE_DUPLICATE_FINDING")
        # A non-scored analysis row is the durable run receipt / alert FK only.
        # It carries NO proposed risks or score into legacy analysis readers.
        analysis = await session.scalar(
            select(Analysis).where(
                Analysis.tenant_id == tenant, Analysis.project_id == project,
                Analysis.source_artifact_id == candidate.artifact_id,
            )
        )
        if analysis is None:
            analysis = Analysis(
                id=uuid4(), tenant_id=tenant, project_id=project, source_artifact_id=candidate.artifact_id,
                analysis_type=AnalysisType.RISK, status=AnalysisStatus.COMPLETED,
                result_json={KEY: {"kind": "provisional_run", "binding": binding.as_json(), "run_id": run_id}},
                coherence_score=None, coherence_breakdown=None, alerts_count=len(risks), completed_at=_now(),
            )
            session.add(analysis)
            await session.flush()
        bound_risks = await _bind_risk_alert_sources(
            session=session, tenant_id=tenant, project_id=project, document_id=document,
            revision_id=revision, risks=[risk for risk in risks if not is_coverage_notice(risk)],
        )
        bound_risks.extend(risk for risk in risks if is_coverage_notice(risk))
        dtos = AlertGenerator(project, analysis.id).generate_risk_alerts(bound_risks)
        gated = []
        alerts: list[Alert] = []
        gate_ordinals = [n for n, risk in enumerate(risks) if requires_review(risk)]
        for ordinal, (risk, digest, dto) in enumerate(zip(risks, hashes, dtos, strict=True)):
            existing_alert = await _load_alert(session, tenant, project, revision, digest)
            if existing_alert is None:
                metadata = dict(dto.alert_metadata or {})
                metadata.update(proposal_metadata(
                    risk=risk, binding=binding, revision_id=revision, ordinal=ordinal,
                    diagnostic=candidate.payload.get("n4_review_diagnostics"),
                ))
                existing_alert = Alert(
                    id=alert_id(tenant, revision, digest), tenant_id=tenant, project_id=project,
                    analysis_id=analysis.id, alert_type=AlertType.RISK, severity=dto.severity,
                    category=dto.category, title=dto.title, message=dto.description, description=dto.description,
                    source_clause_id=dto.source_clause_id, alert_metadata=metadata,
                    status=AlertStatus.OPEN, approval_status=ApprovalStatus.PENDING,
                )
                session.add(existing_alert)
            else:
                meta = marker(existing_alert.alert_metadata or {})
                if meta is None or meta.get("binding") != binding.as_json() or meta.get("finding_hash") != digest:
                    raise StaleCandidateError("SELECTIVE_ALERT_IDENTITY_CONFLICT")
            alerts.append(existing_alert)
            if ordinal in gate_ordinals and existing_alert.approval_status == ApprovalStatus.PENDING:
                gated.append(ordinal)
        await session.flush()
        review = await _review_for_candidate(session, candidate)
        if gated and review is None:
            reason = _gate_reason(risks, gated)
            review = ReviewItemORM(
                id=uuid4(), item_id=document, item_type=str(state["doc_type"]),
                current_status=ReviewStatus.PENDING_REVIEW_REQUIRED, confidence=0.0,
                impact_level=ImpactLevel.HIGH, tenant_id=tenant, project_id=project, document_id=document,
                review_type="selective_review", sla_due_date=_now() + timedelta(days=3),
                item_data={
                    "project_id": str(project), "document_id": str(document),
                    "doc_type": str(state["doc_type"]), "document_filename": state.get("document_filename"),
                    "reason": reason, "risk_count": len(gated), "gate_count": len(gated),
                    "review_mode": REVIEW_MODE,
                    "control_coverage": coverage_fields(candidate.payload.get("n4_review_diagnostics")),
                    **({"section_coverage": section_coverage_fields(candidate.payload.get("n4_review_diagnostics"))}
                       if any(is_coverage_notice(risk) for risk in risks) else {}),
                },
                review_metadata={
                    "tenant_id": str(tenant), "project_id": str(project), "document_id": str(document),
                    "review_type": "selective_review", "trust_candidate_required": True,
                    "candidate_binding": binding.as_json(),
                    KEY: {"schema": SCHEMA, "kind": "gate", "candidate_id": str(candidate.artifact_id),
                          "ordinals": gate_ordinals,
                          "ledger_revision": 0},
                },
                lineage_generation=authority.generation, lineage_fencing_token=authority.fencing_token,
            )
            session.add(review)
            await session.flush()
        elif gated and review is not None and review.current_status not in _PENDING:
            raise StaleCandidateError("SELECTIVE_GATE_CLOSED_WITH_PENDING_FINDINGS")

        # Link only actual gate members. The complete candidate and the alert
        # UUID/hash are unchanged; ungated findings explicitly have no HITL row.
        if review is not None:
            gate = marker(review.review_metadata or {})
            if gate is None or gate.get("kind") != "gate" or gate.get("ordinals") != gate_ordinals:
                raise StaleCandidateError("SELECTIVE_GATE_MEMBERSHIP_MISMATCH")
            if review.item_data.get("review_mode") != REVIEW_MODE:
                review.item_data = {**review.item_data, "review_mode": REVIEW_MODE}
        elif gate_ordinals:
            raise StaleCandidateError("SELECTIVE_GATE_MISSING")
        for ordinal, alert in enumerate(alerts):
            linked_row = str(review.id) if review is not None and ordinal in gate_ordinals else None
            metadata = dict(alert.alert_metadata or {})
            if metadata.get("finding_hash", hashes[ordinal]) != hashes[ordinal] or (
                metadata.get("hitl_review_row_id") is not None
                and metadata.get("hitl_review_row_id") != linked_row
            ):
                raise StaleCandidateError("SELECTIVE_ALERT_IDENTITY_CONFLICT")
            if metadata.get("finding_hash") != hashes[ordinal] or metadata.get("hitl_review_row_id") != linked_row or "hitl_review_row_id" not in metadata:
                alert.alert_metadata = {**metadata, "finding_hash": hashes[ordinal], "hitl_review_row_id": linked_row}
        await session.flush()
        auto_accepted = 0
        if auto_accept_enabled():
            auto_accepted = await _auto_accept_non_gated(
                session, tenant=tenant, project=project, candidate=candidate, binding=binding,
                revision=revision, alerts=alerts, gate_ordinals=gate_ordinals,
            )
        result = {"analysis_id": str(analysis.id), "human_approval_required": bool(gated),
                  "candidate_binding": binding.as_json(), "selective_review_completed": True}
        if auto_accepted:
            result["auto_accepted_count"] = auto_accepted
    if auto_accepted:
        await dispatch_projection(project=project, tenant=tenant)
    return result


async def dispatch_projection(*, project: UUID, tenant: UUID) -> None:
    """Best effort after the commit; the committed projection obligation lets the sweep recover."""
    try:
        from src.core.tasks.project_graph_tasks import enqueue_project_graph

        await enqueue_project_graph(project_id=project, tenant_id=tenant)
    except Exception as exc:
        import structlog

        structlog.get_logger().warning("selective_projection_dispatch_failed", error_type=type(exc).__name__)


async def _reconcile_projection(
    session: AsyncSession, *, tenant: UUID, project: UUID, binding: CandidateBinding,
    revision: UUID, projected: DocumentArtifactORM, now: datetime,
) -> Any:
    """ADR-033 consumes ONLY the cumulative trusted projection. Its old
    materializer is not run again, because all alert rows already exist."""
    from src.analysis.application.risk_alert_reconciliation import (
        ReconcileContext,
        reconcile_risk_alerts,
    )

    trusted_risks = projected.payload["extracted_risks"]
    trusted_bound = await _bind_risk_alert_sources(
        session=session, tenant_id=tenant, project_id=project, document_id=binding.document_id,
        revision_id=revision, risks=trusted_risks,
    )
    trusted_dtos = AlertGenerator(project).generate_risk_alerts(trusted_bound)
    ctx = ReconcileContext(tenant, project, binding.document_id, revision, trusted_projection_only=True)
    await reconcile_risk_alerts(session, ctx, trusted_bound, trusted_dtos)
    # Keep the new decision row as immutable history. When ADR-033 kept
    # exactly one earlier live alert, do not show a second live copy.
    confirmations = projected.payload[KEY]["confirmations"]
    for n, ids in ctx.matched_live_alerts.items():
        if len(ids) != 1:
            continue
        current = await _load_alert(session, tenant, project, revision, confirmations[n]["finding_hash"])
        if current is None or current.approval_status != ApprovalStatus.APPROVED:
            raise StaleCandidateError("SELECTIVE_RECONCILIATION_MEMBERSHIP_MISMATCH")
        current_metadata = dict(current.alert_metadata or {})
        if current_metadata.get("reconciled_into_alert_id") == str(ids[0]):
            continue
        current_metadata["reconciled_into_alert_id"] = str(ids[0])
        current_metadata["history"] = [*current_metadata.get("history", []), {
            "action": "revision_reconciled", "at": now.isoformat() + "Z",
            "retained_alert_id": str(ids[0]), "revision_id": str(revision),
        }]
        current.alert_metadata = current_metadata
        current.status = AlertStatus.RESOLVED
        current.resolved_at = now
        current.resolution_notes = "Integrada en la alerta conservada de la revisión anterior."
    return ctx.result


async def _auto_accept_non_gated(
    session: AsyncSession, *, tenant: UUID, project: UUID, candidate: DocumentArtifactORM,
    binding: CandidateBinding, revision: UUID, alerts: list[Alert], gate_ordinals: list[int],
) -> int:
    """ADR-034 Enmienda 1: accept every non-gated finding at run end, no human.

    Same CAS/lock path as a human confirmation (caller holds document+project
    locks and the processing fence); ONE projection advance for the batch.
    Gated findings (B1 ``requires_review``) are never touched.
    """
    now = _now()
    batch: list[tuple[Alert, dict[str, Any], dict[str, Any]]] = []
    for ordinal, alert in enumerate(alerts):
        if ordinal in gate_ordinals:
            continue
        meta = marker(alert.alert_metadata or {})
        if (
            meta is None or meta.get("decision") is not None
            or alert.approval_status != ApprovalStatus.PENDING or alert.status != AlertStatus.OPEN
        ):
            continue
        finding_hash = str(meta["finding_hash"])
        batch.append((alert, meta, {
            "event_id": str(uuid4()), "action": "CONFIRMED", "actor": AUTO_ACCEPT_ACTOR,
            "at": now.isoformat() + "Z", "reason": None, "finding_hash": finding_hash,
            "candidate_hash": binding.artifact_hash, "idempotency_key": f"auto-accept:{finding_hash}",
            "ledger_revision": 0, "acceptance_source": AUTO_C2PRO, "projection_advanced": True,
        }))
    if not batch:
        return 0
    projected = await SqlAlchemyDocumentArtifactRepository(session).advance_selective_projection_batch(
        candidate, [{k: v for k, v in entry.items() if k != "projection_advanced"} for _, _, entry in batch],
    )
    for alert, meta, entry in batch:
        metadata = dict(alert.alert_metadata or {})
        metadata[KEY] = {**meta, "decision": entry}
        metadata["history"] = [*list(metadata.get("history") or []), {
            **entry, "action": "selective_finding_decided", "decision": "CONFIRMED",
        }]
        metadata["severity_assessment"] = {"status": "ASSESSED", "proposed": None}
        alert.alert_metadata = metadata
        alert.reviewed_at = now
        alert.approval_status = ApprovalStatus.APPROVED
        alert.status = AlertStatus.ACKNOWLEDGED
    await session.flush()
    reconciliation = await _reconcile_projection(
        session, tenant=tenant, project=project, binding=binding, revision=revision,
        projected=projected, now=now,
    )
    session.add(ProjectEventORM(
        event_id=uuid4(), project_id=project, tenant_id=tenant,
        event_type="selective_review.findings_auto_accepted",
        payload={"accepted": [entry for _, _, entry in batch], "candidate": binding.as_json(),
                 "projection": candidate_binding(projected).as_json(),
                 "alert_reconciliation": reconciliation},
        actor=AUTO_ACCEPT_ACTOR, source_revision_id=revision, evidence_refs=[], occurred_at=now, created_at=now,
    ))
    await session.flush()
    return len(batch)


async def decide_finding(
    session: AsyncSession, *, tenant: UUID, project: UUID, binding: CandidateBinding,
    ordinal: int, finding_hash: str, actor: UUID, action: str, reason: str | None,
    review_row_id: UUID | None = None, expected_ledger_revision: int | None = None,
    idempotency_key: str | None = None, expected_revision: UUID | None = None,
) -> tuple[Alert, bool]:
    """Atomic confirmation/dismissal; caller authenticates and owns the transaction."""
    if not enabled():
        raise StaleCandidateError("SELECTIVE_REVIEW_DISABLED")
    if action not in {"CONFIRMED", "DISMISSED"} or (action == "DISMISSED" and not (reason or "").strip()):
        raise StaleCandidateError("SELECTIVE_DECISION_INVALID")
    await _lock_scope(session, tenant, project, binding.document_id)
    candidate = await _load_candidate(session, tenant, project, binding)
    risks = candidate_items(candidate.payload)
    if ordinal < 0 or ordinal >= len(risks) or risk_hash(risks[ordinal]) != finding_hash:
        raise StaleCandidateError("SELECTIVE_FINDING_MEMBERSHIP_MISMATCH")
    if is_coverage_notice(risks[ordinal]) and action != "CONFIRMED":
        raise StaleCandidateError("SELECTIVE_COVERAGE_NOTICE_REQUIRES_ACKNOWLEDGEMENT")
    revision = candidate.document_revision_id
    assert revision is not None
    if expected_revision is not None and revision != expected_revision:
        raise StaleCandidateError("SELECTIVE_REVISION_MISMATCH")
    from src.analysis.application.selective_review_adapters import authorize_decision

    await authorize_decision(session, tenant=tenant, actor=actor, project=project, action=action)
    alert = await _load_alert(session, tenant, project, revision, finding_hash)
    meta = marker(alert.alert_metadata or {}) if alert is not None else None
    if alert is None or meta is None or meta.get("binding") != binding.as_json() or meta.get("ordinal") != ordinal:
        raise StaleCandidateError("SELECTIVE_ALERT_STALE")
    review = await _review_for_candidate(session, candidate)
    gate = marker(review.review_metadata) if review is not None else None
    gated = requires_review(risks[ordinal])
    if gated and (review is None or gate is None or ordinal not in gate.get("ordinals", [])):
        raise StaleCandidateError("SELECTIVE_GATE_MISSING")
    linked_row = str(review.id) if gated and review is not None else None
    if (
        alert.id != alert_id(tenant, revision, finding_hash)
        or meta.get("finding_hash") != finding_hash
        or alert.alert_metadata.get("finding_hash") != finding_hash
        or alert.alert_metadata.get("hitl_review_row_id") != linked_row
    ):
        raise StaleCandidateError("SELECTIVE_ALERT_IDENTITY_CONFLICT")
    if review_row_id is not None and (review is None or review.id != review_row_id or not gated):
        raise StaleCandidateError("SELECTIVE_FINDING_NOT_GATED")
    ledger_revision = int(gate.get("ledger_revision", 0)) if gate else 0
    if expected_ledger_revision is not None and expected_ledger_revision > ledger_revision:
        raise StaleCandidateError("SELECTIVE_LEDGER_REVISION_INVALID")
    existing = meta.get("decision")
    override = False
    if existing is not None:
        if (existing.get("action") == action and existing.get("actor") == str(actor)
                and existing.get("reason") == reason
                and (idempotency_key is None or existing.get("idempotency_key") == idempotency_key)):
            return alert, True
        # Enmienda 1: a human may override a finding C2Pro accepted. A human
        # decision (including a prior override) keeps the 409 rule.
        if (acceptance_source(existing) == AUTO_C2PRO and not gated
                and alert.approval_status == ApprovalStatus.APPROVED):
            override = True
        else:
            raise StaleCandidateError("SELECTIVE_FINDING_ALREADY_DECIDED")
    if not override:
        if gated and review is not None and review.current_status not in _PENDING:
            raise StaleCandidateError("SELECTIVE_GATE_NOT_PENDING")
        if alert.approval_status != ApprovalStatus.PENDING or alert.status != AlertStatus.OPEN:
            raise StaleCandidateError("SELECTIVE_ALERT_NOT_PENDING")

    event_id, now = uuid4(), _now()
    # Confirming an auto-accepted finding leaves the projection as is; only a
    # new confirmation or a dismissal of a projected finding advances it.
    advances = (action == "CONFIRMED") != override
    entry = {
        "event_id": str(event_id), "action": action, "actor": str(actor), "at": now.isoformat() + "Z",
        "reason": reason, "finding_hash": finding_hash, "candidate_hash": binding.artifact_hash,
        "idempotency_key": idempotency_key, "ledger_revision": ledger_revision + 1 if gated else 0,
        "acceptance_source": HUMAN if action == "CONFIRMED" else None,
        "projection_advanced": advances,
    }
    if override and existing is not None:
        entry["supersedes_event_id"] = existing["event_id"]
        entry["supersedes_source"] = AUTO_C2PRO
    coverage_notice = is_coverage_notice(risks[ordinal])
    projected = None
    repository = SqlAlchemyDocumentArtifactRepository(session)
    projection_entry = {k: v for k, v in entry.items() if k != "projection_advanced"}
    if advances and not coverage_notice:
        if action == "CONFIRMED":
            projected = await repository.advance_selective_projection(candidate, projection_entry)
        else:
            projected = await repository.rebuild_selective_projection_without(candidate, projection_entry)
    # A dismissal of a still-pending finding never touches the projection.
    # The decision and its projection (if any) are committed or rolled back together.
    metadata = dict(alert.alert_metadata or {})
    metadata[KEY] = {**meta, "decision": entry}
    history = list(metadata.get("history") or [])
    history.append({**entry, "action": "selective_finding_decided", "decision": action})
    metadata["history"] = history
    if action == "CONFIRMED":
        metadata["severity_assessment"] = {"status": "ASSESSED", "proposed": None}
    alert.alert_metadata = metadata
    alert.reviewed_by, alert.reviewed_at, alert.review_comment = actor, now, reason
    alert.approval_status = ApprovalStatus.APPROVED if action == "CONFIRMED" else ApprovalStatus.REJECTED
    if action == "CONFIRMED":
        # An override keeps the status (ACKNOWLEDGED, or RESOLVED by ADR-033).
        alert.status = alert.status if override else AlertStatus.ACKNOWLEDGED
    else:
        alert.status = AlertStatus.DISMISSED
        alert.resolved_at, alert.resolved_by, alert.resolution_notes = now, actor, reason
        alert.resolved_at, alert.resolved_by, alert.resolution_notes = now, actor, reason
    await session.flush()
    reconciliation = None
    if projected is not None:
        reconciliation = await _reconcile_projection(
            session, tenant=tenant, project=project, binding=binding, revision=revision,
            projected=projected, now=now,
        )
    session.add(ProjectEventORM(
        event_id=event_id, project_id=project, tenant_id=tenant,
        event_type="selective_review.coverage_decided" if coverage_notice else "selective_review.finding_decided",
        payload={**entry, "override": override, "candidate": binding.as_json(),
                 **({"coverage_notice": risks[ordinal]["coverage_notice"]} if coverage_notice else {}),
                 "projection": candidate_binding(projected).as_json() if projected is not None else None,
                 "alert_reconciliation": reconciliation},
        actor=str(actor), source_revision_id=revision, evidence_refs=[], occurred_at=now, created_at=now,
    ))
    await session.flush()
    if gated and review is not None and gate is not None:
        await session.flush()
        pending = []
        for n in gate["ordinals"]:
            other = await _load_alert(session, tenant, project, revision, risk_hash(risks[n]))
            other_meta = marker(other.alert_metadata or {}) if other is not None else None
            if other_meta is None or not other_meta.get("decision"):
                pending.append(n)
        review.review_metadata = {
            **review.review_metadata, KEY: {**gate, "ledger_revision": ledger_revision + 1},
        }
        review.item_data = {**review.item_data, "gate_count": len(pending), "risk_count": len(pending),
            "reason": _gate_reason(risks, pending)}
        if not pending:
            # There is no whole-candidate approval or graph resume in B1.
            review.current_status = ReviewStatus.CLOSED
            review.review_decision = "selective_decisions_complete"
    await session.flush()
    return alert, False
