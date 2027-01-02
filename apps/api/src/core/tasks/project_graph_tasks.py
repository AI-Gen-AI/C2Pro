"""Celery tasks for ADR-017 ProjectGraph execution.

TS-UT-ADR017-TRG-001
"""

from __future__ import annotations

import hashlib
import inspect
import json
import logging
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from langsmith import tracing_context
from sqlalchemy import select, text

from src.analysis.adapters.graph.project_graph import (
    build_project_graph,
    is_project_graph_enabled,
)
from src.analysis.adapters.graph.project_graph_state import ProjectGraphState
from src.analysis.adapters.persistence.coherence_alert_correlation import (
    SqlAlchemyCoherenceAlertCorrelationRunner,
)
from src.analysis.adapters.persistence.document_artifact_repository import (
    SqlAlchemyDocumentArtifactRepository,
)
from src.analysis.adapters.persistence.projection_detail import validate_projection_detail
from src.analysis.adapters.persistence.trusted_artifact_graph_materializer import (
    SqlAlchemyTrustedArtifactGraphMaterializer,
)
from src.analysis.domain.relative_deadline import relative_parts
from src.analysis.ports.document_artifact_repository import IDocumentArtifactRepository
from src.core.database import get_raw_session, init_db
from src.core.dlq.dlq_service import DLQService
from src.core.tasks.async_runtime import run_async_db_task
from src.core.tasks.celery_app import celery_app
from src.core.tasks.project_graph_governance import ProjectGraphGovernance
from src.core.tenants.types import TenantId, require_tenant_id
from src.evidence.domain.runtime_trust import EvidenceTier
from src.health.adapters.b10_runtime import integrated_b10_scoring
from src.health.application.b10_scoring import B10ScoringService
from src.temporal.adapters.persistence.project_snapshot_repository import (
    SqlAlchemyProjectSnapshotRepository,
)

logger = logging.getLogger(__name__)


async def _maybe_await(value: object) -> None:
    if inspect.isawaitable(value):
        await value


async def enqueue_project_graph(
    *,
    project_id: UUID,
    tenant_id: UUID,
    trigger_event_id: UUID | None = None,
    governance: ProjectGraphGovernance | None = None,
) -> bool:
    """Publish a ProjectGraph run. Returns True only if a task was really queued.

    ``False`` = flag disabled or debounced: callers (the reconciler) must not
    count that as an attempt.
    """
    if not await is_project_graph_enabled(tenant_id):
        return False
    active_governance = governance or ProjectGraphGovernance()
    if not await active_governance.should_enqueue_project(project_id):
        return False
    run_project_graph.delay(
        project_id=str(project_id),
        tenant_id=str(tenant_id),
        trigger_event_id=str(trigger_event_id) if trigger_event_id else None,
    )
    return True


def _operational_block_detail(outcome: Any, artifacts: list[Any]) -> dict[str, Any]:
    """Operational facts only (codes, counts, ids): system_recovery has no RLS."""
    coverage = outcome.coverage
    revisions = sorted(str(a.document_revision_id) for a in artifacts)
    evidence = dict(outcome.source_evidence or {})
    reason = outcome.block_reason or outcome.status
    fingerprint = hashlib.sha256(
        json.dumps([reason, evidence, revisions], sort_keys=True).encode("utf-8")
    ).hexdigest()
    return {
        "status": outcome.status,
        "coverage_status": coverage.status if coverage is not None else None,
        "extracted": coverage.extracted if coverage is not None else None,
        "included": coverage.included if coverage is not None else None,
        "excluded": coverage.excluded if coverage is not None else None,
        "excluded_by_reason": dict(coverage.excluded_by_reason) if coverage is not None else {},
        "revision_ids": revisions,
        "evidence": evidence,
        "evidence_fp": fingerprint,
        "blocked_at": datetime.now(UTC).replace(tzinfo=None).isoformat(),
    }


def summarize_canonical_source_revisions(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Summarize only revision-bound XLSX observations, never promote to baselines."""
    groups: dict[tuple[str, str, str, str], int] = defaultdict(int)
    for row in rows:
        family = str(row.get("family") or "")
        document_id = str(row.get("document_id") or "")
        revision_id = str(row.get("revision_id") or "")
        blob_hash = str(row.get("blob_hash") or "")
        if (
            family not in {"budget", "schedule"}
            or not document_id
            or not revision_id
            or not blob_hash
        ):
            continue
        groups[(family, document_id, revision_id, blob_hash)] += 1
    return [
        {
            "family": family,
            "document_id": doc,
            "revision_id": revision,
            "blob_sha256": digest,
            "observed_rows": count,
            "role": "source_observation_only_not_approved_baseline",
        }
        for (family, doc, revision, digest), count in sorted(groups.items())
    ]


async def persist_provisional_source_discrepancies(
    session: Any,
    *,
    project_id: UUID,
    tenant_id: TenantId,
    comparison: dict[str, Any] | None,
) -> bool:
    """Append only changed source-cited observations; NEVER canonical alerts/scores.

    Uses project + tenant scoped latest-event lookup, and the ProjectGraph
    transaction owns the commit. Exact repeat runs produce no duplicate event.
    """
    findings = (comparison or {}).get("findings")
    if not isinstance(findings, list) or not findings:
        return False
    if any(
        item.get("state") != "PROVISIONAL"
        or item.get("scored") is not False
        or relative_parts(item) is None
        for item in findings
    ):
        raise ValueError("SOURCE_DISCREPANCY_MUST_BE_PROVISIONAL_AND_BI_SOURCED")
    from src.temporal.adapters.persistence.models import ProjectEventORM

    event_type = "project_graph.source_discrepancies_observed"
    encoded = json.dumps(findings, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    fingerprint = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
    last = (
        await session.execute(
            select(ProjectEventORM.payload)
            .where(
                ProjectEventORM.project_id == project_id,
                ProjectEventORM.tenant_id == tenant_id,
                ProjectEventORM.event_type == event_type,
            )
            .order_by(ProjectEventORM.occurred_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if isinstance(last, dict) and last.get("fingerprint") == fingerprint:
        return False

    # The reference shape is the EvidenceRef contract (ref_id, source, tier,
    # locator). The document provenance the comparator cites travels in the
    # locator: a bare {document_id, revision_id, ...} dict does not validate,
    # and every later ingestion of this project reads these rows back through
    # ProjectEvent.
    references = [
        {
            "ref_id": f"{source['document_id']}:{source['revision_id']}:{source['role']}",
            "source": "document_source_discrepancy",
            # Source-cited, not verified: the finding is provisional and unscored.
            "tier": EvidenceTier.WEAK.value,
            "locator": json.dumps(
                {
                    "document_id": source["document_id"],
                    "revision_id": source["revision_id"],
                    "source_locator": source["source_locator"],
                    "role": source["role"],
                    **({"unit_sha256": source["unit_sha256"]} if source.get("unit_sha256") else {}),
                    **({"blob_sha256": source["blob_sha256"]} if source.get("blob_sha256") else {}),
                    **(
                        {"source_quote_sha256": source["source_quote_sha256"]}
                        if source.get("source_quote_sha256")
                        else {}
                    ),
                },
                sort_keys=True,
                separators=(",", ":"),
            ),
        }
        for finding in findings
        for source in finding["sources"]
    ]
    now = datetime.now(UTC).replace(tzinfo=None)
    session.add(
        ProjectEventORM(
            project_id=project_id,
            tenant_id=tenant_id,
            event_type=event_type,
            payload={
                "state": "PROVISIONAL",
                "scoring_policy": "not_scored",
                "requires_human_review": True,
                "fingerprint": fingerprint,
                "findings": findings,
            },
            evidence_refs=references,
            actor="project_graph_source_comparator",
            occurred_at=now,
            created_at=now,
        )
    )
    await session.flush()
    return True


async def run_project_graph_once(
    *,
    project_id: UUID,
    tenant_id: TenantId,
    artifact_repository: IDocumentArtifactRepository,
    trigger_event_id: UUID | None = None,
    structured_source_refs: list[dict[str, Any]] | None = None,
    structured_source_units: list[dict[str, Any]] | None = None,
    structured_document_quotes: list[dict[str, Any]] | None = None,
    snapshot_repository: Any | None = None,
    b10_scoring: B10ScoringService | None = None,
    knowledge_graph_materializer: Any | None = None,
    alert_correlation_runner: Any | None = None,
    risk_source_clause_id_loader: Any | None = None,
    canonical_state_materializer: Any | None = None,
) -> dict[str, object]:
    # #714: canonical input is TRUSTED artifacts only -- never a pending
    # PROPOSED candidate, even when it is the newest row for its document.
    artifacts = await artifact_repository.list_trusted_for_project(
        project_id=project_id,
        tenant_id=tenant_id,
    )
    canonical_outcome = None
    canonical_state = None
    if canonical_state_materializer is not None:
        # Same trusted artifact set as the graph; not source-only XLSX or
        # pending PROPOSED candidates. Runtime callback owns DB transaction.
        canonical_outcome, canonical_state = await canonical_state_materializer(artifacts)
        if canonical_outcome.status in ("created", "unchanged", "selective_projection_read_only"):
            if canonical_state is None:
                raise RuntimeError("CANONICAL_STATE_PROJECTION_ACK_MISSING_STATE")
            if canonical_state.project_id != project_id or canonical_state.tenant_id != tenant_id:
                raise RuntimeError("CANONICAL_STATE_PROJECTION_IDENTITY_MISMATCH")
            expected_revisions = {
                UUID(str(artifact.document_revision_id)) for artifact in artifacts
            }
            if set(canonical_state.document_revision_ids) != expected_revisions:
                raise RuntimeError("CANONICAL_STATE_PROJECTION_REVISION_MISMATCH")
        elif canonical_state is not None:
            raise RuntimeError("CANONICAL_STATE_UNVERIFIED_PROJECTION")
        if canonical_outcome.status == "no_trusted_artifacts" and artifacts:
            raise RuntimeError("CANONICAL_STATE_UNEXPECTED_EMPTY_TRUSTED_SET")
    graph_input: ProjectGraphState = {
        "project_id": project_id,
        "tenant_id": tenant_id,
        "trigger_event_id": trigger_event_id,
        "previous_snapshot_id": None,
        "changed_artifact_ids": [],
        "artifacts": artifacts,
        "structured_source_refs": list(structured_source_refs or []),
        "structured_source_units": list(structured_source_units or []),
        "structured_document_quotes": list(structured_document_quotes or []),
        "coherence_result": None,
        "impact_result": None,
        "health_result": None,
        "snapshot_id": None,
        "node_results": [],
        "artifact_repository": artifact_repository,
    }
    if canonical_outcome is not None:
        graph_input["canonical_materialization_status"] = canonical_outcome.status
    if canonical_state is not None:
        graph_input["canonical_project_state"] = canonical_state
    if artifacts:
        # An empty successful lookup is different from a failed lookup.
        # Neither is permission to score a persisted VERIFIED claim.
        if risk_source_clause_id_loader is None:
            graph_input["risk_source_binding_status"] = "NOT_CONFIGURED"
        else:
            try:
                clause_ids = await risk_source_clause_id_loader(artifacts)
            except Exception:  # noqa: BLE001
                logger.warning("project_graph.risk_source_clause_binding_failed", exc_info=True)
                graph_input["risk_source_binding_status"] = "UNAVAILABLE"
            else:
                graph_input["risk_source_binding_status"] = (
                    "AVAILABLE" if clause_ids else "EMPTY"
                )
                if clause_ids:
                    graph_input["risk_source_clause_ids"] = dict(clause_ids)
    if snapshot_repository is not None:
        graph_input["snapshot_repository"] = snapshot_repository
    if b10_scoring is not None:
        graph_input["b10_scoring"] = b10_scoring
    if alert_correlation_runner is not None:
        graph_input["alert_correlation_runner"] = alert_correlation_runner
    # Structured quotes/trusted artifacts may contain documentary text.
    with tracing_context(enabled=False, parent=False):
        result = await build_project_graph().ainvoke(graph_input)
    failed_nodes = [
        node.node
        for node in result.get("node_results", [])
        if getattr(getattr(node, "status", None), "value", None) == "failed"
    ]
    if failed_nodes:
        raise RuntimeError(f"ProjectGraph execution failed: {', '.join(failed_nodes)}")
    if snapshot_repository is not None and artifacts and result.get("snapshot_id") is None:
        raise RuntimeError("ProjectGraph snapshot missing; trusted projection not acknowledged")
    graph_materialization: dict[str, int] | None = None
    if knowledge_graph_materializer is not None:
        materialized = await knowledge_graph_materializer.materialize_trusted_artifacts(
            project_id=project_id,
            tenant_id=tenant_id,
            artifacts=artifacts,
        )
        graph_materialization = {
            "node_count": materialized.node_count,
            "edge_count": materialized.edge_count,
        }
    # #714: a successful graph is NOT sufficient to acknowledge that the
    # canonical ProjectState has been materialized. JV1 verified-subset: a state
    # projected from the verified subset (possibly partial risk coverage) IS a
    # projected state and is acknowledged; unverified risks are carried as
    # coverage metadata instead of blocking. Only a TRUE block (no usable
    # source: no physical clauses, missing clause revisions, reconciliation
    # required) leaves the obligation unacked -- and it is recorded as a
    # terminal ``blocked`` row with a reason so it does not burn retries.
    # Legacy callers without a canonical dependency retain their original
    # acknowledgement behavior.
    canonical_blocked = canonical_outcome is not None and canonical_outcome.status in {
        "no_trusted_artifacts",
        "source_provenance_unavailable",
        "reconciliation_required",
    }
    mark_projected = getattr(artifact_repository, "mark_loaded_projected", None)
    mark_blocked = getattr(artifact_repository, "mark_loaded_blocked", None)
    projected = 0
    blocked_obligations = 0
    if not canonical_blocked:
        if mark_projected is not None:
            projected = await mark_projected(project_id=project_id, tenant_id=tenant_id)
    elif (
        mark_blocked is not None
        and canonical_outcome is not None
        and canonical_outcome.status != "no_trusted_artifacts"
    ):
        blocked_obligations = await mark_blocked(
            project_id=project_id,
            tenant_id=tenant_id,
            reason=canonical_outcome.block_reason or canonical_outcome.status,
            detail=_operational_block_detail(canonical_outcome, artifacts),
        )
    return {
        "status": "partial_canonical_state" if canonical_blocked else "ok",
        "projected_obligations": projected,
        "blocked_obligations": blocked_obligations,
        "artifact_count": len(artifacts),
        "canonical_state_materialization": (
            {
                "status": canonical_outcome.status,
                "clause_count": canonical_outcome.clause_count,
                "risk_count": canonical_outcome.risk_count,
                "trusted_revisions": canonical_outcome.trusted_revisions,
                "rejected_unverified_risks": canonical_outcome.rejected_unverified_risks,
                "block_reason": canonical_outcome.block_reason,
                # Counts and codes only: no risk text in task results either.
                "coverage": (
                    canonical_outcome.coverage.model_dump(
                        mode="json", exclude={"excluded_risks"}
                    )
                    if canonical_outcome.coverage is not None
                    else None
                ),
            }
            if canonical_outcome is not None
            else None
        ),
        "structured_source_revision_count": len(structured_source_refs or []),
        "structured_source_comparison": _json_safe(result.get("structured_source_comparison")),
        "snapshot_id": str(result["snapshot_id"]) if result.get("snapshot_id") else None,
        "knowledge_graph_materialization": graph_materialization,
        "node_result_count": len(result.get("node_results", [])),
        "coherence_result": _json_safe(_serializable(result.get("coherence_result"))),
        "node_results": _summarize_node_results(result.get("node_results", [])),
    }


def _serializable(value: object) -> object:
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    return value


def _json_safe(value: object) -> Any:
    """Coerce to plain JSON types (Celery's json result backend)."""
    from pydantic_core import to_jsonable_python

    return to_jsonable_python(value, fallback=str)


def _summarize_node_results(node_results: Any) -> list[dict[str, object]]:
    """Small JSON summary of ``NodeResult`` envelopes -- never the models.

    The Celery result must stay JSON-serializable; node ``data`` payloads are
    domain objects and are deliberately excluded.
    """
    summaries: list[dict[str, object]] = []
    for node in node_results or []:
        status = getattr(node, "status", None)
        error = getattr(node, "error", None)
        summaries.append(
            {
                "node": getattr(node, "node", None),
                "status": getattr(status, "value", status),
                "error_type": getattr(error, "error_type", None),
                "degradation_reason": getattr(node, "degradation_reason", None),
            }
        )
    return summaries


async def _run_project_graph_async(
    *,
    project_id: UUID,
    tenant_id: TenantId,
    trigger_event_id: UUID | None = None,
    governance: ProjectGraphGovernance | None = None,
) -> dict[str, object]:
    active_governance = governance or ProjectGraphGovernance()
    if not await active_governance.acquire_tenant_slot(tenant_id):
        run_project_graph.apply_async(
            kwargs={
                "project_id": str(project_id),
                "tenant_id": str(tenant_id),
                "trigger_event_id": str(trigger_event_id) if trigger_event_id else None,
            },
            countdown=active_governance.requeue_countdown_seconds,
        )
        return {"status": "requeued", "artifact_count": 0, "node_result_count": 0}

    await _maybe_await(init_db())
    try:
        async with get_raw_session() as session:
            try:
                await session.execute(text(f"SET LOCAL app.current_tenant = '{tenant_id}'"))
                from src.documents.application.structured_source_units import (
                    load_canonical_source_units,
                )

                # Read canonical immutable source revisions through their own
                # tenant-scoped provenance seam. Never create DocumentArtifact
                # or ProjectGraph materialization obligations from these rows.
                rows: list[dict[str, Any]] = []
                for family in ("budget", "schedule"):
                    rows.extend(
                        await load_canonical_source_units(
                            session=session,
                            tenant_id=tenant_id,
                            project_id=project_id,
                            family=family,
                        )
                    )
                source_refs = summarize_canonical_source_revisions(rows)
                from src.analysis.adapters.graph.source_clause_evidence import (
                    load_revision_bound_source_quotes,
                )

                quotes = await load_revision_bound_source_quotes(
                    session=session,
                    tenant_id=tenant_id,
                    project_id=project_id,
                )
                from src.analysis.adapters.persistence.risk_source_clause_binding import (
                    load_trusted_risk_source_clause_ids,
                )

                async def _risk_source_loader(trusted: list[Any]) -> dict[str, str]:
                    return await load_trusted_risk_source_clause_ids(
                        session,
                        tenant_id=tenant_id,
                        project_id=project_id,
                        artifacts=trusted,
                        strict_on_error=True,
                    )

                # Canonical ProjectState is a separate tenant-scoped read model.
                # Bind it ONLY to current TRUSTED+ACTIVE artifact revisions and
                # their physical clause rows, in the same ProjectGraph transaction.
                from src.documents.adapters.persistence.sqlalchemy_document_repository import (
                    SqlAlchemyDocumentRepository,
                )
                from src.project_state.adapters.persistence.project_state_repository import (
                    SqlAlchemyProjectStateRepository,
                )
                from src.project_state.application.materialize_trusted_state import (
                    materialize_trusted_state_if_absent,
                    read_selective_trusted_state,
                )
                from src.project_state.application.trusted_artifact_projector import (
                    TrustedRevisionBundle,
                )

                document_repository = SqlAlchemyDocumentRepository(session)
                project_state_repository = SqlAlchemyProjectStateRepository(session)

                async def _canonical_state_materializer(
                    trusted_artifacts: list[Any],
                ) -> tuple[Any, Any]:
                    bundles = []
                    for trusted in trusted_artifacts:
                        doc_id = UUID(trusted.document_id)
                        revision_id = UUID(str(trusted.document_revision_id))
                        physical = await document_repository.list_clauses_bound_to_revision(
                            tenant_id,
                            doc_id,
                            revision_id,
                        )
                        # The caller's artifact_repository is the authoritative
                        # TRUSTED+ACTIVE tenant-scoped reader. Do not trust an
                        # artifact-provided boolean or inferred doc status.
                        bundles.append(
                            TrustedRevisionBundle(
                                artifact=trusted,
                                source_clauses=tuple(physical),
                                trust_state="trusted",
                                lifecycle_status="active",
                            )
                        )
                    from src.analysis.domain.selective_review import PROJECTION, marker

                    if any(
                        (marker({"selective_review": trusted.selective_review}) or {}).get("kind") == PROJECTION
                        for trusted in trusted_artifacts
                    ):
                        return read_selective_trusted_state(
                            project_id=project_id, tenant_id=tenant_id, bundles=bundles,
                        )
                    outcome = await materialize_trusted_state_if_absent(
                        project_id=project_id,
                        tenant_id=tenant_id,
                        bundles=bundles,
                        repository=project_state_repository,
                    )
                    canonical = (
                        await project_state_repository.get(project_id, tenant_id)
                        if outcome.status in ("created", "unchanged")
                        else None
                    )
                    return outcome, canonical

                result = await run_project_graph_once(
                    project_id=project_id,
                    tenant_id=tenant_id,
                    trigger_event_id=trigger_event_id,
                    risk_source_clause_id_loader=_risk_source_loader,
                    canonical_state_materializer=_canonical_state_materializer,
                    artifact_repository=SqlAlchemyDocumentArtifactRepository(session),
                    structured_source_refs=source_refs,
                    structured_source_units=rows,
                    structured_document_quotes=quotes,
                    snapshot_repository=SqlAlchemyProjectSnapshotRepository(session),
                    b10_scoring=integrated_b10_scoring(session),
                    knowledge_graph_materializer=SqlAlchemyTrustedArtifactGraphMaterializer(
                        session
                    ),
                    # Same session/transaction; a reconciliation failure fails the
                    # run (node FAILED -> RuntimeError -> rollback), never a partial commit.
                    alert_correlation_runner=SqlAlchemyCoherenceAlertCorrelationRunner(
                        session, project_id=project_id, tenant_id=tenant_id
                    ),
                )
                # Persist only PROVISIONAL, dual-source citations in the same
                # transaction as Tier-2. No promotion to canonical alerts.
                comparison = result.get("structured_source_comparison")
                if comparison is not None and not isinstance(comparison, dict):
                    raise RuntimeError("STRUCTURED_SOURCE_COMPARISON_MALFORMED")
                await persist_provisional_source_discrepancies(
                    session,
                    project_id=project_id,
                    tenant_id=tenant_id,
                    comparison=comparison,
                )
                await session.commit()
                await active_governance.clear_project_pending(project_id)
                return result
            except Exception:
                await session.rollback()
                logger.exception(
                    "project_graph_run_failed",
                    extra={
                        "project_id": str(project_id),
                        "tenant_id": str(tenant_id),
                        "trigger_event_id": str(trigger_event_id) if trigger_event_id else None,
                    },
                )
                raise
    finally:
        await active_governance.release_tenant_slot(tenant_id)


async def record_project_graph_dead_letter(
    *,
    project_id: UUID,
    tenant_id: TenantId,
    trigger_event_id: UUID | None,
    error: Exception,
) -> UUID:
    return await DLQService().push(
        tenant_id=tenant_id,
        task_type="project_graph.run",
        document_id=None,
        payload={
            "project_id": str(project_id),
            "tenant_id": str(tenant_id),
            "trigger_event_id": str(trigger_event_id) if trigger_event_id else None,
        },
        error_message=str(error),
        error_traceback=None,
        max_retries=0,
    )


async def _record_project_graph_dead_letter_with_db(
    *,
    project_id: UUID,
    tenant_id: TenantId,
    trigger_event_id: UUID | None,
    error: Exception,
) -> UUID:
    await _maybe_await(init_db())
    return await record_project_graph_dead_letter(
        project_id=project_id,
        tenant_id=tenant_id,
        trigger_event_id=trigger_event_id,
        error=error,
    )


@celery_app.task(
    name="project_graph.run",
    bind=True,
    max_retries=3,
    retry_backoff=True,
    retry_backoff_max=60,
)
def run_project_graph(
    self: Any,  # noqa: ARG001
    *,
    project_id: str,
    tenant_id: str,
    trigger_event_id: str | None = None,
) -> dict[str, object]:
    project_uuid = UUID(project_id)
    tenant_uuid = require_tenant_id(tenant_id)
    trigger_uuid = UUID(trigger_event_id) if trigger_event_id else None
    try:
        return run_async_db_task(
            _run_project_graph_async(
                project_id=project_uuid,
                tenant_id=tenant_uuid,
                trigger_event_id=trigger_uuid,
            )
        )
    except Exception as exc:
        if self.request.retries >= self.max_retries:
            run_async_db_task(
                _record_project_graph_dead_letter_with_db(
                    project_id=project_uuid,
                    tenant_id=tenant_uuid,
                    trigger_event_id=trigger_uuid,
                    error=exc,
                )
            )
            raise
        raise self.retry(exc=exc, countdown=60) from exc


__all__ = [
    "enqueue_project_graph",
    "reevaluate_exhausted_projections",
    "record_project_graph_dead_letter",
    "run_project_graph",
    "run_project_graph_once",
]


# -- #714 durable trusted -> ProjectGraph reconciliation ------------------------

RECONCILE_BATCH_SIZE = 50
RECONCILE_GRACE_SECONDS = 120
MAX_RECONCILE_ENQUEUES = 12

_PENDING_PROJECTIONS_SQL = text(
    """
    SELECT tenant_id, project_id,
           min(enqueue_attempts) AS attempts,
           min(coalesce(last_checked_at, created_at)) AS oldest
      FROM system_recovery.trusted_projection_index
     WHERE projection_state = 'pending'
       AND created_at <= (clock_timestamp() AT TIME ZONE 'UTC')
                          - make_interval(secs => :grace)
     GROUP BY tenant_id, project_id
     ORDER BY oldest
     LIMIT :limit
    """
)

# Attempts are counted PER ARTIFACT row. The project is dispatched while any
# pending row still has budget (``min``), so an old exhausted row can never
# starve a newer obligation; only rows with budget left are incremented.
_TOUCH_PENDING_SQL = text(
    """
    UPDATE system_recovery.trusted_projection_index
       SET last_checked_at = (clock_timestamp() AT TIME ZONE 'UTC'),
           enqueue_attempts = enqueue_attempts
               + CASE WHEN enqueue_attempts < :max_attempts THEN :increment ELSE 0 END
     WHERE tenant_id = cast(:tenant_id as uuid)
       AND project_id = cast(:project_id as uuid)
       AND projection_state = 'pending'
    """
)


async def reconcile_trusted_projections(
    *,
    batch_size: int = RECONCILE_BATCH_SIZE,
    grace_seconds: int = RECONCILE_GRACE_SECONDS,
) -> dict[str, int]:
    """Re-dispatch trusted commits whose ProjectGraph projection was lost.

    Scans only the internal system_recovery routing table (no business rows,
    no RLS bypass). A pending obligation older than the fast-path grace is
    re-enqueued through the normal ``enqueue_project_graph``; it is only
    ever cleared by a completed ProjectGraph run (``mark_loaded_projected``).
    Flag-disabled tenants are skipped without being marked projected.

    Hardening (JV1): a deterministic block is recorded by the run itself as
    terminal ``blocked`` (never scanned here); attempts are per artifact; an
    attempt is counted only when a task was really queued (a debounced or
    flag-disabled enqueue is not an attempt); repeated failures stop after
    ``MAX_RECONCILE_ENQUEUES`` and the row stays pending as operator evidence,
    recoverable with ``project_graph.reevaluate_exhausted``.
    """
    counts = {
        "scanned": 0, "enqueued": 0, "flag_disabled": 0, "exhausted": 0, "debounced": 0,
    }
    await _maybe_await(init_db())
    async with get_raw_session() as session:
        rows = (
            await session.execute(
                _PENDING_PROJECTIONS_SQL, {"grace": grace_seconds, "limit": batch_size}
            )
        ).all()
        for row in rows:
            counts["scanned"] += 1
            tenant_id = require_tenant_id(str(row.tenant_id))
            project_id = UUID(str(row.project_id))
            increment = 0
            if int(row.attempts) >= MAX_RECONCILE_ENQUEUES:
                counts["exhausted"] += 1
                logger.error(
                    "trusted_projection_reconcile_exhausted",
                    extra={"project_id": str(project_id), "tenant_id": str(tenant_id)},
                )
            elif not await is_project_graph_enabled(tenant_id):
                counts["flag_disabled"] += 1
            elif await enqueue_project_graph(project_id=project_id, tenant_id=tenant_id):
                counts["enqueued"] += 1
                increment = 1
            else:
                counts["debounced"] += 1
            await session.execute(
                _TOUCH_PENDING_SQL,
                {
                    "tenant_id": str(tenant_id),
                    "project_id": str(project_id),
                    "increment": increment,
                    "max_attempts": MAX_RECONCILE_ENQUEUES,
                },
            )
        await session.commit()
    logger.info("trusted_projection_reconcile", extra=counts)
    return counts


@celery_app.task(name="project_graph.reconcile_trusted_projections")
def reconcile_trusted_projections_task() -> dict[str, int]:
    return run_async_db_task(reconcile_trusted_projections())


# -- JV1 operator recovery for rows stuck before the verified-subset fix --------

REEVALUATE_RULES_VERSION = "jv1-verified-subset-1"

_REEVALUATE_CANDIDATES_SQL = text(
    """
    SELECT artifact_id, project_id, projection_state, enqueue_attempts,
           artifact_version, artifact_hash, projection_detail
      FROM system_recovery.trusted_projection_index
     WHERE tenant_id = cast(:tenant_id as uuid)
       AND (cast(:project_id as uuid) IS NULL OR project_id = cast(:project_id as uuid))
       AND (projection_state = 'blocked'
            OR (projection_state = 'pending' AND enqueue_attempts >= :max_attempts))
     ORDER BY created_at
       FOR UPDATE
    """
)

_REEVALUATE_REOPEN_SQL = text(
    """
    UPDATE system_recovery.trusted_projection_index
       SET projection_state = 'pending',
           enqueue_attempts = 0,
           last_checked_at = NULL,
           projection_detail = cast(:detail as jsonb),
           updated_at = (clock_timestamp() AT TIME ZONE 'UTC')
     WHERE artifact_id = cast(:artifact_id as uuid)
       AND tenant_id = cast(:tenant_id as uuid)
    """
)


def _artifact_fingerprint(row: Any) -> str:
    return hashlib.sha256(
        f"{row.artifact_id}:{row.artifact_version}:{row.artifact_hash}:{REEVALUATE_RULES_VERSION}".encode()
    ).hexdigest()


def _already_reevaluated(row: Any, artifact_fp: str) -> bool:
    """True when this artifact was re-evaluated under these rules and ended
    blocked again with the same evidence: re-running cannot change the outcome."""
    detail = row.projection_detail if isinstance(row.projection_detail, dict) else {}
    previous = detail.get("reevaluation")
    if row.projection_state != "blocked" or not isinstance(previous, dict):
        return False
    if previous.get("artifact_fp") != artifact_fp:
        return False
    at_reopen = previous.get("evidence_fp_at_reopen")
    return at_reopen is None or at_reopen == detail.get("evidence_fp")


async def reevaluate_exhausted_projections(
    *, tenant_id: UUID, project_id: UUID | None = None, force: bool = False
) -> dict[str, int]:
    """Operator recovery: re-open exhausted/blocked obligations for ONE re-run.

    Tenant-scoped (optionally one project) and idempotent. A row re-evaluated
    for the same artifact (id/version/hash + rules version) that ended blocked
    again with unchanged evidence is skipped; it re-opens only when the
    artifact or the block evidence changed, or with ``force``. Re-opened rows
    are committed BEFORE publishing: ``pending``, attempts 0, ``last_checked_at``
    NULL, original ``created_at`` -- so if the publish is lost (crash/broker
    down) the regular reconciler dispatches them after the grace period.
    ``projection_detail`` keeps operational data only (no risk text).
    """
    counts = {
        "reopened": 0, "skipped_unchanged": 0, "projects": 0, "enqueued": 0,
        "debounced": 0, "enqueue_failed": 0,
    }
    await _maybe_await(init_db())
    tenant = require_tenant_id(str(tenant_id))
    reopened_projects: set[UUID] = set()
    async with get_raw_session() as session:
        rows = (
            await session.execute(
                _REEVALUATE_CANDIDATES_SQL,
                {
                    "tenant_id": str(tenant),
                    "project_id": str(project_id) if project_id else None,
                    "max_attempts": MAX_RECONCILE_ENQUEUES,
                },
            )
        ).all()
        for row in rows:
            artifact_fp = _artifact_fingerprint(row)
            if not force and _already_reevaluated(row, artifact_fp):
                counts["skipped_unchanged"] += 1
                continue
            old = row.projection_detail if isinstance(row.projection_detail, dict) else {}
            detail = {
                "reevaluation": {
                    "requested_at": datetime.now(UTC).replace(tzinfo=None).isoformat(),
                    "previous_state": row.projection_state,
                    "previous_attempts": int(row.enqueue_attempts),
                    "previous_reason": old.get("reason"),
                    "artifact_fp": artifact_fp,
                    "evidence_fp_at_reopen": old.get("evidence_fp"),
                    "force": bool(force),
                }
            }
            validate_projection_detail(detail)  # operational data only (no RLS table)
            await session.execute(
                _REEVALUATE_REOPEN_SQL,
                {
                    "artifact_id": str(row.artifact_id),
                    "tenant_id": str(tenant),
                    "detail": json.dumps(detail, sort_keys=True),
                },
            )
            counts["reopened"] += 1
            reopened_projects.add(UUID(str(row.project_id)))
        await session.commit()
    projects = sorted(reopened_projects, key=str)
    counts["projects"] = len(projects)
    for project in projects:
        try:
            queued = await enqueue_project_graph(project_id=project, tenant_id=tenant)
        except Exception:  # noqa: BLE001 - rows are committed and reconciler-recoverable
            logger.exception(
                "trusted_projection_reevaluate_publish_failed",
                extra={"project_id": str(project), "tenant_id": str(tenant)},
            )
            counts["enqueue_failed"] += 1
            continue
        counts["enqueued" if queued else "debounced"] += 1
    logger.info("trusted_projection_reevaluate", extra=counts)
    return counts


@celery_app.task(name="project_graph.reevaluate_exhausted")
def reevaluate_exhausted_task(
    tenant_id: str, project_id: str | None = None, force: bool = False
) -> dict[str, int]:
    return run_async_db_task(
        reevaluate_exhausted_projections(
            tenant_id=UUID(tenant_id),
            project_id=UUID(project_id) if project_id else None,
            force=force,
        )
    )
