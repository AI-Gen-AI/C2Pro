"""HITL REST endpoints: review queue, approve, reject, escalate."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any
from uuid import UUID

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, status

from src.analysis.adapters.persistence.n4_approval import review_n4_approvable
from src.analysis.domain.trust import (
    BoundReviewRequiresTrustDecision,
    ensure_legacy_decision_allowed,
    review_decision_ready,
)
from src.core.auth.dependencies import get_current_user
from src.core.auth.models import User
from src.core.observability.monitoring import record_hitl_decision
from src.core.security import CurrentTenantId, CurrentUserId, security_scheme
from src.modules.hitl.adapters.http.dependencies import (
    get_hitl_service,
    get_resume_workflow_use_case,  # TASK-BCK-024
    get_review_queue_repo,
)
from src.modules.hitl.adapters.http.schemas import (
    ApproveRequest,
    RejectRequest,
    ResumeWorkflowRequest,  # TASK-BCK-024
    ResumeWorkflowResponse,  # TASK-BCK-024
    ReviewItemResponse,
    ReviewQueueResponse,
    RouteForReviewRequest,
)
from src.modules.hitl.adapters.persistence.repository import (
    SqlAlchemyReviewQueueRepository,
)
from src.modules.hitl.application.approval_authority import (
    PromotionNotAuthorized,
    ReconciliationBlocksApproval,
)
from src.modules.hitl.application.final_decision_authorization import (
    AuthorizedFinalDecider,
    FinalDecisionNotAuthorized,
    authorize_final_decider,
)
from src.modules.hitl.application.finding_reconciliation_service import ReconciliationStale
from src.modules.hitl.application.ports import HumanInTheLoopService
from src.modules.hitl.application.project_review_authorization import (
    ProjectAuthorizationDenied,
    ProjectAuthorizationUnavailable,
    ProjectCapability,
    ProjectReviewAuthorizer,
)
from src.modules.hitl.application.resume_workflow_use_case import (  # TASK-BCK-024
    N4CoverageGapsError,
    ResumeWorkflowUseCase,
    WorkflowDecision,
    require_n4_coverage_ready,
)
from src.modules.hitl.application.resume_workflow_use_case import (
    ResumeWorkflowRequest as UseCaseResumeRequest,
)
from src.modules.hitl.domain.entities import (
    AWAITING_DECISION_STATUSES,
    ReviewItem,
    ReviewStatus,
)
from src.temporal.application.project_snapshot_trigger import (
    record_project_event_and_enqueue_snapshot,
)
from src.temporal.domain.project_snapshot import SnapshotTrigger

logger = structlog.get_logger()

router = APIRouter(
    prefix="/hitl",
    tags=["HITL"],
    dependencies=[Depends(security_scheme)],
    responses={404: {"description": "Not found"}},
)


async def _record_hitl_correction_snapshot(
    *,
    item_id: UUID,
    item_data: dict[str, Any],
    metadata: dict[str, Any],
    tenant_id: CurrentTenantId,
    decision: ReviewStatus,
    reviewer: str | None,
) -> None:
    """Record a project-scoped human decision and enqueue its temporal snapshot."""
    project_id_raw = metadata.get("project_id") or item_data.get("project_id")
    if project_id_raw is None:
        logger.info("hitl_correction_snapshot_skipped_no_project", item_id=str(item_id))
        return

    try:
        project_id = UUID(str(project_id_raw))
    except (TypeError, ValueError):
        logger.warning(
            "hitl_correction_snapshot_skipped_invalid_project",
            item_id=str(item_id),
            project_id=project_id_raw,
        )
        return

    try:
        await record_project_event_and_enqueue_snapshot(
            project_id=project_id,
            tenant_id=tenant_id,
            event_type="hitl.correction",
            payload={
                "review_item_id": str(item_id),
                "decision": decision.value,
                "reviewer": reviewer,
            },
            trigger=SnapshotTrigger.HITL_CORRECTION,
            actor=reviewer,
        )
    except Exception:  # noqa: BLE001 - a temporal trigger must not block a reviewed decision.
        logger.warning(
            "hitl_correction_snapshot_trigger_failed",
            item_id=str(item_id),
            tenant_id=str(tenant_id),
            exc_info=True,
        )


def _final_decider(current_user: Any, tenant_id: Any) -> AuthorizedFinalDecider:
    """The server-authenticated human of THIS tenant, or 403 -- before any review state is read or changed."""
    try:
        return authorize_final_decider(current_user, tenant_id=tenant_id)
    except FinalDecisionNotAuthorized as exc:
        logger.warning("hitl_final_decision_denied", tenant_id=str(tenant_id))
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            detail={"code": "final_decision_not_authorized", "message": str(exc)},
        ) from exc


def _project_refusal(exc: Exception) -> HTTPException:
    """S5-02 denial mapping. 403 when the actor can already see the project's review (it lacks APPROVE_CANDIDATE);
    404 when it cannot (no existence leak); 403 fail-closed when the authorizer cannot even be built."""
    if isinstance(exc, ProjectAuthorizationDenied) and not exc.visible:
        return HTTPException(
            status.HTTP_404_NOT_FOUND, detail={"code": "review_unavailable", "message": "no actionable review for tenant"}
        )
    if isinstance(exc, ProjectAuthorizationDenied):
        return HTTPException(
            status.HTTP_403_FORBIDDEN,
            detail={"code": "project_capability_required", "message": f"{exc.capability.value} on this review's project is required"},
        )
    return HTTPException(
        status.HTTP_403_FORBIDDEN,
        detail={"code": "project_authorization_unavailable", "message": str(exc)},
    )


async def _require_project_approval_for_legacy_row(
    service: Any, existing: ReviewItem, decider: AuthorizedFinalDecider
) -> None:
    """The non-graph decision path (no thread) does not pass through ``ResumeWorkflowUseCase``: same authority here."""
    raw = (existing.metadata or {}).get("project_id")
    try:
        project_id = UUID(str(raw)) if raw else None
    except ValueError:
        project_id = None
    try:
        await ProjectReviewAuthorizer.for_repository(service.review_queue_repo).require(
            tenant_id=decider.tenant_id,
            user_id=decider.user_id,
            project_id=project_id,
            capability=ProjectCapability.APPROVE_CANDIDATE,
        )
    except (ProjectAuthorizationDenied, ProjectAuthorizationUnavailable) as exc:
        raise _project_refusal(exc) from exc
    except (ReconciliationBlocksApproval, PromotionNotAuthorized, ReconciliationStale) as exc:
        raise _reconciliation_refusal(exc) from exc


def _reconciliation_refusal(
    exc: ReconciliationBlocksApproval | PromotionNotAuthorized | ReconciliationStale,
) -> HTTPException:
    """S5-04 / S5-05. 409 when the candidate cannot be approved as it stands; 403 when the approver's authority is
    gone at the moment of the promotion (the whole promotion transaction was rolled back)."""
    if isinstance(exc, ReconciliationStale):
        return HTTPException(
            status.HTTP_409_CONFLICT, detail={"code": "reconciliation_stale", "message": str(exc)}
        )
    if isinstance(exc, ReconciliationBlocksApproval):
        return HTTPException(
            status.HTTP_409_CONFLICT,
            detail={
                "code": "reconciliation_blocks_approval",
                "message": str(exc),
                "blockers": list(exc.blockers),
                "derivations": list(exc.derivations),
                "inconsistencies": list(exc.inconsistencies),
            },
        )
    return HTTPException(
        status.HTTP_403_FORBIDDEN, detail={"code": "promotion_not_authorized", "message": str(exc)}
    )


def _n4_coverage_refusal(exc: N4CoverageGapsError) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={
            "code": exc.code,
            "message": str(exc),
            "pending_windows": exc.pending_windows,
        },
    )


def _exposed_binding(metadata: dict[str, Any]) -> dict[str, Any] | None:
    """The exact candidate a structured-source review gates (shown to the reviewer)."""
    if metadata.get("trust_kind") != "structured_source":
        return None
    binding = metadata.get("candidate_binding")
    return dict(binding) if isinstance(binding, dict) else None


def _to_review_item_response(item: ReviewItem) -> ReviewItemResponse:
    row_id_raw = item.metadata.get("row_id")
    from src.analysis.domain.selective_review import REVIEW_MODE, marker

    selective = marker(item.metadata)
    item_data = item.item_data
    if selective is not None and selective.get("kind") == "gate":
        item_data = {**item_data, "review_mode": REVIEW_MODE}
    return ReviewItemResponse(
        item_id=item.item_id,
        item_type=item.item_type,
        current_status=item.current_status,
        confidence=item.confidence,
        impact_level=item.impact_level,
        approved_by=item.approved_by,
        approved_at=item.approved_at,
        sla_due_date=item.sla_due_date,
        created_at=item.created_at,
        item_data=item_data,
        row_id=UUID(str(row_id_raw)) if row_id_raw else None,
        resumable=bool(item.metadata.get("thread_id")),
        decision_ready=review_decision_ready(item.metadata),
        trust_kind="structured_source"
        if item.metadata.get("trust_kind") == "structured_source"
        else None,
        candidate_binding=_exposed_binding(item.metadata),
        health_use=item.metadata.get("health_use") if item.metadata.get("trust_kind") == "structured_source" else None,
    )


async def _with_n4_approval(item: ReviewItem, repo: SqlAlchemyReviewQueueRepository) -> ReviewItemResponse:
    response = _to_review_item_response(item)
    if (response.row_id is not None and item.current_status in AWAITING_DECISION_STATUSES
            and (item.metadata.get("review_type") == "analysis_critique"
                 or "analysis_n4_coverage" in item.metadata or "n4_coverage" in item.item_data)
            and repo.tenant_id is not None):
        raw = item.metadata.get("document_id")
        response.approvable = await review_n4_approvable(
            repo.session, tenant_id=repo.tenant_id, review_row_id=response.row_id,
            document_id=UUID(str(raw)) if raw else None,
        )
    return response


# -- Endpoints ----------------------------------------------------------------


@router.post(
    "/route",
    response_model=ReviewItemResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Route an item for HITL review",
)
async def route_for_review(
    payload: RouteForReviewRequest,
    _tenant_id: CurrentTenantId,
    service: HumanInTheLoopService = Depends(get_hitl_service),
) -> ReviewItemResponse:
    result_status = await service.route_for_review(
        item_id=payload.item_id,
        item_type=payload.item_type,
        confidence=payload.confidence,
        impact_level=payload.impact_level,
        item_data=payload.item_data,
    )
    item = await service.review_queue_repo.get_review_item(payload.item_id)
    if item is None:
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "Item was routed but not found.")
    logger.info(
        "hitl_item_routed",
        item_id=str(payload.item_id),
        status=result_status.value,
    )
    return _to_review_item_response(item)


@router.get(
    "/queue",
    response_model=ReviewQueueResponse,
    summary="List items in the review queue",
)
async def list_review_queue(
    _tenant_id: CurrentTenantId,
    status_filter: ReviewStatus | None = Query(None, alias="status"),
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    project_id: UUID | None = Query(None, description="Filter by project"),
    repo: SqlAlchemyReviewQueueRepository = Depends(get_review_queue_repo),
) -> ReviewQueueResponse:
    items = await repo.list_by_status(
        status=status_filter,
        skip=skip,
        limit=limit,
        project_id=project_id,
    )
    total = await repo.count_by_status(
        status=status_filter,
        project_id=project_id,
    )
    return ReviewQueueResponse(
        items=[await _with_n4_approval(i, repo) for i in items],
        total=total,
    )


@router.get(
    "/queue/{item_id}",
    response_model=ReviewItemResponse,
    summary="Get a single review item",
)
async def get_review_item(
    item_id: UUID,
    _tenant_id: CurrentTenantId,
    repo: SqlAlchemyReviewQueueRepository = Depends(get_review_queue_repo),
) -> ReviewItemResponse:
    item = await repo.get_review_item(item_id)
    if item is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Review item {item_id} not found.")
    return await _with_n4_approval(item, repo)


async def _resolve_decision_row(
    service: HumanInTheLoopService, item_id: UUID, row_id: UUID | None
) -> ReviewItem:
    """The review row a decision acts on.

    C2PRO #714: with ``row_id`` the decision is pinned to that exact row --
    it must belong to ``item_id`` -- and never re-resolved by the shared
    business key, so a replaced review (candidate superseded, row CLOSED)
    refuses the decision instead of forwarding it to its successor.
    """
    existing = await service.review_queue_repo.get_review_item(row_id or item_id)
    if existing is None or (row_id is not None and existing.item_id != item_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Review item {item_id} not found.")
    return existing


async def _approve_and_resume_workflow(
    *,
    item_id: UUID,
    review_id: UUID | None = None,
    reviewer_name: str,
    resume_use_case: ResumeWorkflowUseCase,
    decider: AuthorizedFinalDecider,
    row_id: str | None = None,
) -> ReviewItem:
    """Approve a graph-gated review (one carrying a real thread_id) by
    resuming its actual LangGraph workflow -- C2PRO P0b HITL approve/resume
    hotfix.

    Production evidence: POST /queue/{item_id}/approve returned 200 and the
    row flipped to APPROVED, but ResumeWorkflowUseCase was never invoked --
    no analyses row, no graph.completed, document stuck at
    parsed_pending_analysis, Health never readable. approve_item() only
    ever flipped a status flag; it has no notion of a workflow to resume.

    Raises HTTPException(502) on a genuine resume failure -- see the
    "_with_errors" branch below -- so the caller never reports a workflow
    resume as if it were a clean success. The review's APPROVED status is
    NOT rolled back on that path: ResumeWorkflowUseCase durably records the
    human decision before attempting resume, by design, so a mechanical
    resume failure never erases an audit trail entry. The explicit 502
    tells the caller the workflow itself did not resume and needs
    operator/retry attention.
    """
    try:
        result = await resume_use_case.execute(
            review_id=review_id or item_id,
            request=UseCaseResumeRequest(
                decision=WorkflowDecision.APPROVE,
                feedback="",
                approved_by=reviewer_name,
                decider=decider,
            ),
        )
    except N4CoverageGapsError as exc:
        raise _n4_coverage_refusal(exc) from exc
    except ValueError as exc:
        error_msg = str(exc)
        if "not found" in error_msg:
            raise HTTPException(status.HTTP_404_NOT_FOUND, error_msg) from exc
        raise HTTPException(status.HTTP_400_BAD_REQUEST, error_msg) from exc
    except FinalDecisionNotAuthorized as exc:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            detail={"code": "final_decision_not_authorized", "message": str(exc)},
        ) from exc
    except (ProjectAuthorizationDenied, ProjectAuthorizationUnavailable) as exc:
        raise _project_refusal(exc) from exc
    except (ReconciliationBlocksApproval, PromotionNotAuthorized, ReconciliationStale) as exc:
        raise _reconciliation_refusal(exc) from exc
    except Exception as exc:  # noqa: BLE001
        # C2PRO P0b true-resume hotfix: a genuine resume failure now RAISES
        # out of the use case instead of being swallowed into a
        # "_with_errors" status, because the decision is no longer recorded
        # before the workflow has actually completed. Keep the explicit 502
        # contract so the caller still learns the workflow did not resume --
        # but note the review now deliberately stays PENDING and retryable,
        # instead of the previous false "APPROVED yet nothing ran".
        logger.error(
            "hitl_approve_resume_failed",
            item_id=str(item_id),
            error=str(exc),
            exc_info=True,
        )
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY,
            f"Resuming the analysis workflow failed; the review is unchanged: {exc}",
        ) from exc

    if result.status.endswith("_with_errors"):
        logger.error(
            "hitl_approve_resume_failed",
            item_id=str(item_id),
            resume_status=result.status,
            message=result.message,
        )
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY,
            f"Review approved, but resuming the analysis workflow failed: {result.message}",
        )

    # C2PRO P0b legacy canonical-selection hotfix: re-fetch by the EXACT
    # row primary key the caller already resolved (existing.metadata
    # ["row_id"] at the call site), not by item_id again. Once resume
    # flips this row to APPROVED, it can now tie on status with an older
    # historical row that shares item_id and was already APPROVED --
    # re-resolving by the ambiguous business key can then silently return
    # that OTHER row's data instead of the one this request just acted on.
    lookup_id = UUID(row_id) if row_id else item_id
    item = await resume_use_case.review_queue_repo.get_review_item(lookup_id)
    if item is None:  # pragma: no cover - execute() above already confirmed the row exists
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Review item {item_id} not found.")
    return item


@router.post(
    "/queue/{item_id}/approve",
    response_model=ReviewItemResponse,
    summary="Approve a review item",
)
async def approve_item(
    item_id: UUID,
    payload: ApproveRequest,
    _tenant_id: CurrentTenantId,
    current_user: Annotated[User, Depends(get_current_user)],
    service: HumanInTheLoopService = Depends(get_hitl_service),
    resume_use_case: ResumeWorkflowUseCase = Depends(get_resume_workflow_use_case),
) -> ReviewItemResponse:
    # SECURITY (EPIC-OPS-DOCFLOW Stream C): reviewer identity is bound to the
    # authenticated session, never to client-supplied values — otherwise any
    # authenticated user could forge a review as another user. ApproveRequest
    # carries no reviewer fields by design.
    # SECURITY (HIGH, S5): only an active human of the tenant may take the final decision (VIEWER/API/inactive: 403),
    # decided BEFORE any review state is read.
    decider = _final_decider(current_user, _tenant_id)
    existing = await _resolve_decision_row(service, item_id, payload.row_id)
    from src.analysis.domain.selective_review import marker

    if marker(existing.metadata) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Decide cada hallazgo; la revisión no aprueba el candidato completo.")

    if existing.metadata.get("thread_id"):
        # Graph-gated review (analysis_critique): approval must resume the
        # SAME LangGraph thread/checkpoint this review was created from.
        #
        # C2PRO #649: no hitl.correction is appended here. The V3
        # finalization commits it atomically with the decision, keyed by
        # resume_operation_id, so this response -- which is ALSO what every
        # idempotent replay (double click, lost-response retry) returns --
        # must never add another one.
        item = await _approve_and_resume_workflow(
            item_id=item_id,
            review_id=payload.row_id or item_id,
            reviewer_name=current_user.full_name,
            resume_use_case=resume_use_case,
            decider=decider,
            row_id=existing.metadata.get("row_id"),
        )
    else:
        await _require_project_approval_for_legacy_row(service, existing, decider)
        # A legacy/non-graph approval must not bypass the same N4 coverage gate.
        try:
            require_n4_coverage_ready(existing, approve=True)
        except N4CoverageGapsError as exc:
            raise _n4_coverage_refusal(exc) from exc
        try:
            item = await service.approve_item(
                item_id=payload.row_id or item_id,
                reviewer_id=current_user.id,
                reviewer_name=current_user.full_name,
            )
        except N4CoverageGapsError as exc:
            raise _n4_coverage_refusal(exc) from exc
        except BoundReviewRequiresTrustDecision as exc:
            logger.warning(
                "hitl_legacy_decision_refused_bound_review",
                item_id=str(item_id),
                operation="approve",
            )
            raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))

        # Non-graph review: approve_item() refuses anything not pending, so
        # reaching this line means THIS request made the decision.
        await _record_hitl_correction_snapshot(
            item_id=item.item_id,
            item_data=item.item_data,
            metadata=item.metadata,
            tenant_id=_tenant_id,
            decision=item.current_status,
            reviewer=item.approved_by,
        )
    logger.info("hitl_item_approved", item_id=str(item_id), reviewer=current_user.full_name)
    return _to_review_item_response(item)


@router.post(
    "/queue/{item_id}/reject",
    response_model=ReviewItemResponse,
    summary="Reject a review item",
)
async def reject_item(
    item_id: UUID,
    payload: RejectRequest,
    _tenant_id: CurrentTenantId,
    current_user: Annotated[User, Depends(get_current_user)],
    service: HumanInTheLoopService = Depends(get_hitl_service),
    resume_use_case: ResumeWorkflowUseCase = Depends(get_resume_workflow_use_case),
) -> ReviewItemResponse:
    decider = _final_decider(current_user, _tenant_id)  # SECURITY (HIGH, S5): before any state is read
    existing = await _resolve_decision_row(service, item_id, payload.row_id)
    from src.analysis.domain.selective_review import marker

    if marker(existing.metadata) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Decide cada hallazgo; la revisión no aprueba el candidato completo.")

    if existing.metadata.get("thread_id"):
        # Graph-gated review: rejection must also terminate the SAME
        # LangGraph thread/checkpoint (state.workflow_terminated), not just
        # flip a status flag, for the same reason approval must resume it.
        try:
            await resume_use_case.execute(
                review_id=payload.row_id or item_id,
                request=UseCaseResumeRequest(
                    decision=WorkflowDecision.REJECT,
                    feedback=payload.reason,
                    approved_by=current_user.full_name,
                    decider=decider,
                ),
            )
        except FinalDecisionNotAuthorized as exc:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                detail={"code": "final_decision_not_authorized", "message": str(exc)},
            ) from exc
        except (ProjectAuthorizationDenied, ProjectAuthorizationUnavailable) as exc:
            raise _project_refusal(exc) from exc
        except (ReconciliationBlocksApproval, PromotionNotAuthorized, ReconciliationStale) as exc:
            raise _reconciliation_refusal(exc) from exc
        except ValueError as exc:
            error_msg = str(exc)
            if "not found" in error_msg:
                raise HTTPException(status.HTTP_404_NOT_FOUND, error_msg) from exc
            raise HTTPException(status.HTTP_400_BAD_REQUEST, error_msg) from exc
        # C2PRO P0b legacy canonical-selection hotfix: re-fetch by the same
        # row primary key `existing` was already resolved to, not item_id
        # again -- see _approve_and_resume_workflow's matching comment for
        # why re-resolving by item_id after the status flip can return a
        # different, historical row sharing this item_id.
        #
        # C2PRO #649: read-only. The rejection reason is written once, by the
        # V3 finalization, from the operation's own feedback. Rewriting it
        # here let an idempotent replay with a different reason mutate an
        # already-finalized decision; a replay now returns the STORED row.
        existing_row_id = existing.metadata.get("row_id")
        lookup_id = UUID(existing_row_id) if existing_row_id else item_id
        item = await service.review_queue_repo.get_review_item(lookup_id)
        if item is None:  # pragma: no cover - execute() above already confirmed the row exists
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"Review item {item_id} not found.")
    else:
        await _require_project_approval_for_legacy_row(service, existing, decider)
        if existing.current_status not in AWAITING_DECISION_STATUSES:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                f"Item {item_id} cannot be rejected from status {existing.current_status.value}.",
            )
        try:
            ensure_legacy_decision_allowed(existing.metadata)
        except BoundReviewRequiresTrustDecision as exc:
            logger.warning(
                "hitl_legacy_decision_refused_bound_review",
                item_id=str(item_id),
                operation="reject",
            )
            raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
        item = existing
        item.current_status = ReviewStatus.REJECTED
        # SECURITY (EPIC-OPS-DOCFLOW Stream C): reviewer identity is bound to
        # the authenticated session, never to client-supplied values —
        # otherwise any authenticated user could forge a rejection as
        # another user.
        item.approved_by = current_user.full_name
        item.approved_at = datetime.now(UTC)
        item.metadata["rejection_reason"] = payload.reason
        await service.review_queue_repo.update_review_item(item)

        # Non-graph review only; graph-gated rejections record their single
        # hitl.correction inside the V3 finalization (C2PRO #649).
        await _record_hitl_correction_snapshot(
            item_id=item.item_id,
            item_data=item.item_data,
            metadata=item.metadata,
            tenant_id=_tenant_id,
            decision=item.current_status,
            reviewer=item.approved_by,
        )
    logger.info("hitl_item_rejected", item_id=str(item_id), reviewer=current_user.full_name)
    return _to_review_item_response(item)


@router.post(
    "/queue/{item_id}/release",
    response_model=ReviewItemResponse,
    summary="Release an approved item (mark as CLOSED)",
)
async def release_item(
    item_id: UUID,
    _tenant_id: CurrentTenantId,
    _user_id: CurrentUserId,
    service: HumanInTheLoopService = Depends(get_hitl_service),
) -> ReviewItemResponse:
    try:
        item = await service.release_item(item_id)
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))
    logger.info("hitl_item_released", item_id=str(item_id))
    return _to_review_item_response(item)


@router.post(
    "/escalate",
    summary="Check SLAs and escalate overdue items",
)
async def check_and_escalate(
    _tenant_id: CurrentTenantId,
    service: HumanInTheLoopService = Depends(get_hitl_service),
) -> dict[str, Any]:
    results = await service.check_and_escalate_slas()
    return {
        "escalated_count": len(results),
        "items": [
            {
                "item_id": str(r.item_id),
                "is_overdue": r.is_overdue,
                "new_status": r.new_status.value,
                "message": r.message,
            }
            for r in results
        ],
    }


# TASK-BCK-024: Resume workflow after HITL approval/rejection
@router.post(
    "/resume/{review_id}",
    operation_id="resumeHitlWorkflow",
    response_model=ResumeWorkflowResponse,
    status_code=status.HTTP_200_OK,
    summary="Resume workflow after HITL approval/rejection",
    description="""
    Resume a LangGraph workflow after HITL review decision.

    This endpoint handles both approval and rejection decisions from human reviewers:

    - **Approve**: The workflow resumes from the interrupt point with the approved status.
      Human feedback is injected into the workflow state and execution continues.

    - **Reject**: The workflow terminates gracefully. The rejection reason is stored
      for audit purposes but no further workflow steps are executed.

    **Prerequisites**:
    - Review item must exist and be in `PENDING_REVIEW_REQUIRED` or `PENDING_REVIEW_CONDITIONAL` status
    - Review item must have a valid `checkpoint_id` and `thread_id` from the interrupted workflow

    **Metrics**: This endpoint emits Prometheus metrics for monitoring:
    - `c2pro_hitl_resume_total` - Total resume attempts by decision and status
    - `c2pro_hitl_resume_latency_seconds` - Resume operation latency
    - `c2pro_hitl_resume_errors_total` - Errors by type
    """,
    responses={
        200: {
            "description": "Workflow resume operation completed successfully",
            "content": {
                "application/json": {
                    "examples": {
                        "approved": {
                            "summary": "Workflow resumed after approval",
                            "value": {
                                "review_id": "45cc5455-8770-4949-9fb2-9a9426851c20",
                                "status": "resumed",
                                "message": "Workflow resumed with feedback: Approved by PM reviewer",
                            },
                        },
                        "rejected": {
                            "summary": "Workflow terminated after rejection",
                            "value": {
                                "review_id": "45cc5455-8770-4949-9fb2-9a9426851c20",
                                "status": "rejected",
                                "message": "Workflow rejected with feedback: Rejected - requires legal review",
                            },
                        },
                    }
                }
            },
        },
        400: {
            "description": "Invalid request - review item not pending or missing checkpoint data"
        },
        404: {"description": "Review item not found"},
        422: {"description": "Validation error - invalid decision value or feedback too long"},
    },
    tags=["HITL", "Workflow"],
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {
                    "examples": {
                        "approve": {
                            "summary": "Approve and resume workflow",
                            "value": {
                                "decision": "approve",
                                "feedback": "Approved by PM reviewer",
                            },
                        },
                        "reject": {
                            "summary": "Reject and terminate workflow",
                            "value": {
                                "decision": "reject",
                                "feedback": "Rejected - legal clause is ambiguous",
                            },
                        },
                    }
                }
            },
        }
    },
)
async def resume_workflow(
    review_id: UUID,
    payload: ResumeWorkflowRequest,
    tenant_id: CurrentTenantId,
    current_user: Annotated[User, Depends(get_current_user)],
    use_case: ResumeWorkflowUseCase = Depends(get_resume_workflow_use_case),
) -> ResumeWorkflowResponse:
    """
    Resume a LangGraph workflow after HITL review decision.

    Handles both approval (resumes workflow) and rejection (terminates workflow).
    Updates review item status and injects decision into workflow state.

    Args:
        review_id: ID of the review item to resume
        payload: Decision (approve/reject) and feedback

    Returns:
        ResumeWorkflowResponse with status and message

    Raises:
        HTTPException 404: Review item not found
        HTTPException 400: Review item not in pending status or missing checkpoint
    """
    # SECURITY (HIGH, S5): /resume used to carry NO actor at all. It now requires the same authenticated human of the
    # tenant as /approve and /reject, before any state is read, and records who decided.
    decider = _final_decider(current_user, tenant_id)
    try:
        # Convert string decision to enum
        decision = WorkflowDecision(payload.decision)

        # Create use case request
        from src.modules.hitl.application.resume_workflow_use_case import (
            ResumeWorkflowRequest as UseCaseRequest,
        )

        request = UseCaseRequest(
            decision=decision,
            feedback=payload.feedback,
            approved_by=decider.display_name,
            decider=decider,
        )

        # Execute use case
        result = await use_case.execute(review_id=review_id, request=request)

        # TASK-BCK-032: update tenant-scoped approval-rate gauge + audit log
        record_hitl_decision(str(tenant_id), payload.decision)

        logger.info(
            "workflow_resumed",
            review_id=str(review_id),
            tenant_id=str(tenant_id),
            decision=payload.decision,
            status=result.status,
        )

        return ResumeWorkflowResponse(
            review_id=result.review_id,
            status=result.status,
            message=result.message,
        )

    except FinalDecisionNotAuthorized as exc:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            detail={"code": "final_decision_not_authorized", "message": str(exc)},
        ) from exc
    except (ProjectAuthorizationDenied, ProjectAuthorizationUnavailable) as exc:
        raise _project_refusal(exc) from exc
    except (ReconciliationBlocksApproval, PromotionNotAuthorized, ReconciliationStale) as exc:
        raise _reconciliation_refusal(exc) from exc
    except N4CoverageGapsError as exc:
        raise _n4_coverage_refusal(exc) from exc
    except ValueError as exc:
        error_msg = str(exc)
        if "not found" in error_msg:
            raise HTTPException(status.HTTP_404_NOT_FOUND, error_msg)
        raise HTTPException(status.HTTP_400_BAD_REQUEST, error_msg)
