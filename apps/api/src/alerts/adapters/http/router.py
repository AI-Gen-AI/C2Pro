"""
HTTP Adapter for Alerts Module.

FastAPI router using hexagonal architecture use cases.
Refers to Suite ID: TS-UC-ALR-LST-001, TS-UC-ALR-REV-001, TS-UC-ALR-RSV-001, TS-BUG-ALRT-IMPORT-001, TS-BCK-050-001.

Phase B: Migrating from legacy router.py to hexagonal architecture.
"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.alerts.application.dtos import (
    AlertHistoryResponse,
    AlertListResponse,
    AlertResponse,
    AlertWorkspaceSettingsPayload,
    AttachEvidenceRequest,
    BulkOperationResponse,
    BulkResolveRequest,
    BulkReviewRequest,
    CreateAlertRequest,
    EvidenceResponse,
    ResolveAlertRequest,
    ReviewAlertRequest,
)
from src.alerts.application.mappers import AlertMapper
from src.alerts.application.ocr_quote_projection import attach_ocr_quote_boxes
from src.alerts.application.ports.alert_repository import IAlertRepository
from src.alerts.application.ports.tenant_repository import ITenantRepository
from src.alerts.application.use_cases.attach_alert_evidence_use_case import (
    AlertNotFoundError as EvidenceAlertNotFoundError,
)
from src.alerts.application.use_cases.attach_alert_evidence_use_case import (
    AttachAlertEvidenceUseCase,
)
from src.alerts.application.use_cases.bulk_resolve_alerts_use_case import (
    BulkResolveAlertsUseCase,
)
from src.alerts.application.use_cases.bulk_review_alerts_use_case import (
    BulkReviewAlertsUseCase,
    BulkReviewPolicyError,
)
from src.alerts.application.use_cases.create_alert_use_case import CreateAlertUseCase
from src.alerts.application.use_cases.get_alert_workspace_settings_use_case import (
    GetAlertWorkspaceSettingsUseCase,
)
from src.alerts.application.use_cases.list_alerts_use_case import ListAlertsUseCase
from src.alerts.application.use_cases.resolve_alert_use_case import (
    AlertNotFoundError as ResolveAlertNotFoundError,
)
from src.alerts.application.use_cases.resolve_alert_use_case import (
    ResolveAlertUseCase,
)
from src.alerts.application.use_cases.review_alert_use_case import (
    AlertNotFoundError as ReviewAlertNotFoundError,
)
from src.alerts.application.use_cases.review_alert_use_case import (
    ReviewAlertUseCase,
)
from src.alerts.application.use_cases.update_alert_workspace_settings_use_case import (
    UpdateAlertWorkspaceSettingsUseCase,
)
from src.alerts.domain.contract_deadline import DeadlineStatusRequired
from src.alerts.domain.models import Alert
from src.analysis.domain.trust import StaleCandidateError
from src.coherence.application.disposition_review import CoherenceReviewRescoreUnavailable
from src.coherence.structured_source_binding import revalidate_listed_alert_source_bindings
from src.core.database import get_session
from src.core.security import CurrentTenantId, CurrentUserId, security_scheme
from src.modules.hitl.application.finding_review_authorization import FindingReviewerNotAuthorized
from src.modules.hitl.application.project_review_authorization import ProjectAuthorizationDenied
from src.projects.adapters.persistence.models import ProjectORM

router = APIRouter(prefix="/alerts", tags=["alerts"], dependencies=[Depends(security_scheme)])
project_alerts_router = APIRouter(
    prefix="/projects",
    tags=["alerts"],
    dependencies=[Depends(security_scheme)],
)


async def require_project_in_tenant(
    project_id: UUID,
    tenant_id: CurrentTenantId,
    session: AsyncSession = Depends(get_session),
) -> None:
    """404 for a project that is not the caller's tenant's, even when it holds no alerts.

    An empty 200 for a foreign project cannot be told apart from an own project without alerts. An own project
    without alerts keeps answering 200 with an empty list.
    """
    owned = await session.scalar(
        select(ProjectORM.id).where(ProjectORM.id == project_id, ProjectORM.tenant_id == tenant_id)
    )
    if owned is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")


def get_alert_repository(
    session: AsyncSession = Depends(get_session),
) -> IAlertRepository:
    from src.alerts.adapters.persistence.alert_repository import SqlAlchemyAlertRepository

    return SqlAlchemyAlertRepository(session=session)


def get_tenant_repository(
    session: AsyncSession = Depends(get_session),
) -> ITenantRepository:
    from src.alerts.adapters.persistence.tenant_repository import SqlAlchemyTenantRepository

    return SqlAlchemyTenantRepository(session=session)


def get_list_alerts_use_case(
    repository: IAlertRepository = Depends(get_alert_repository),
) -> ListAlertsUseCase:
    return ListAlertsUseCase(repository=repository)


def get_create_alert_use_case(
    repository: IAlertRepository = Depends(get_alert_repository),
) -> CreateAlertUseCase:
    return CreateAlertUseCase(repository=repository)


def get_review_alert_use_case(
    repository: IAlertRepository = Depends(get_alert_repository),
    session: AsyncSession = Depends(get_session),
) -> ReviewAlertUseCase:
    from src.coherence.application.disposition_review import (
        acquire_coherence_review_lock,
        rescore_coherence_after_review,
    )

    async def pre_review(alert_id: UUID, tenant_id: UUID, decision: str) -> None:
        await acquire_coherence_review_lock(
            session=session,
            alert_id=alert_id,
            tenant_id=tenant_id,
            decision=decision,
        )

    async def post_review(
        alert: Alert,
        tenant_id: UUID,
        decision: str,
    ) -> None:
        await rescore_coherence_after_review(
            session=session,
            alert=alert,
            tenant_id=tenant_id,
            decision=decision,
        )

    async def selective_review(alert_id: UUID, tenant_id: UUID, user_id: UUID, decision: str, comment: str) -> AlertResponse | None:
        from src.analysis.domain.selective_review import enabled

        if not enabled():
            return None
        from src.analysis.application.selective_review_adapters import review_alert_if_selective

        return await review_alert_if_selective(
            session, alert_id=alert_id, tenant=tenant_id, user_id=user_id, decision=decision, comment=comment,
        )

    return ReviewAlertUseCase(
        repository=repository,
        selective_review_handler=selective_review,
        pre_review_handler=pre_review,
        post_review_handler=post_review,
    )


def get_resolve_alert_use_case(
    repository: IAlertRepository = Depends(get_alert_repository),
) -> ResolveAlertUseCase:
    return ResolveAlertUseCase(repository=repository)


def get_bulk_review_use_case(
    repository: IAlertRepository = Depends(get_alert_repository),
) -> BulkReviewAlertsUseCase:
    return BulkReviewAlertsUseCase(repository=repository)


def get_attach_evidence_use_case(
    repository: IAlertRepository = Depends(get_alert_repository),
) -> AttachAlertEvidenceUseCase:
    return AttachAlertEvidenceUseCase(repository=repository)


def get_bulk_resolve_use_case(
    resolve_use_case: ResolveAlertUseCase = Depends(get_resolve_alert_use_case),
) -> BulkResolveAlertsUseCase:
    return BulkResolveAlertsUseCase(resolve_use_case=resolve_use_case)


def get_get_settings_use_case(
    repository: ITenantRepository = Depends(get_tenant_repository),
) -> GetAlertWorkspaceSettingsUseCase:
    return GetAlertWorkspaceSettingsUseCase(repository=repository)


def get_update_settings_use_case(
    repository: ITenantRepository = Depends(get_tenant_repository),
) -> UpdateAlertWorkspaceSettingsUseCase:
    return UpdateAlertWorkspaceSettingsUseCase(repository=repository)


@router.get(
    "/workspace-settings",
    response_model=AlertWorkspaceSettingsPayload,
    summary="Get alert workspace settings",
)
async def get_alert_workspace_settings(
    tenant_id: CurrentTenantId,
    use_case: GetAlertWorkspaceSettingsUseCase = Depends(get_get_settings_use_case),
) -> AlertWorkspaceSettingsPayload:
    try:
        return await use_case.execute(tenant_id)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))


@router.put(
    "/workspace-settings",
    response_model=AlertWorkspaceSettingsPayload,
    summary="Save alert workspace settings",
)
async def put_alert_workspace_settings(
    payload: AlertWorkspaceSettingsPayload,
    tenant_id: CurrentTenantId,
    use_case: UpdateAlertWorkspaceSettingsUseCase = Depends(get_update_settings_use_case),
) -> AlertWorkspaceSettingsPayload:
    try:
        return await use_case.execute(tenant_id, payload)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))


@router.post(
    "",
    response_model=AlertResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create alert",
)
async def create_alert(
    request: CreateAlertRequest,
    tenant_id: CurrentTenantId,
    user_id: CurrentUserId,
    create_use_case: CreateAlertUseCase = Depends(get_create_alert_use_case),
) -> AlertResponse:
    alert = await create_use_case.execute(
        project_id=request.project_id,
        tenant_id=tenant_id,
        user_id=user_id,
        rule_code=request.rule_code,
        category=request.category,
        severity=request.severity,
        message=request.message,
        affected_entities=request.affected_entities,
    )
    return AlertMapper.to_response(alert, tenant_id)


@router.get(
    "/projects/{project_id}",
    response_model=AlertListResponse,
    summary="List alerts for a project",
)
async def list_project_alerts(
    project_id: UUID,
    tenant_id: CurrentTenantId,
    list_use_case: ListAlertsUseCase = Depends(get_list_alerts_use_case),
    status_filter: str | None = None,
    category: str | None = None,
    severity: str | None = None,
    _project: None = Depends(require_project_in_tenant),
    session: AsyncSession = Depends(get_session),
) -> AlertListResponse:
    response = await list_use_case.execute_for_project(
        project_id=project_id,
        tenant_id=tenant_id,
        status=status_filter,
        category=category,
        severity=severity,
    )
    await revalidate_listed_alert_source_bindings(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        alerts=response.items,
    )
    await attach_ocr_quote_boxes(session, tenant_id=tenant_id, project_id=project_id, alerts=response.items)
    from src.analysis.domain.selective_review import enabled

    if enabled():
        from src.analysis.application.selective_review_adapters import (
            list_selective_review_summaries,
        )

        response.selective_reviews = await list_selective_review_summaries(
            session, tenant=tenant_id, project=project_id,
        )
    return response


@project_alerts_router.get(
    "/{project_id}/alerts",
    response_model=AlertListResponse,
    summary="List alerts for a project",
)
async def list_project_alerts_compatibility(
    project_id: UUID,
    tenant_id: CurrentTenantId,
    list_use_case: ListAlertsUseCase = Depends(get_list_alerts_use_case),
    status_filter: str | None = None,
    category: str | None = None,
    severity: str | None = None,
    _project: None = Depends(require_project_in_tenant),
    session: AsyncSession = Depends(get_session),
) -> AlertListResponse:
    return await list_project_alerts(
        project_id=project_id,
        tenant_id=tenant_id,
        list_use_case=list_use_case,
        status_filter=status_filter,
        category=category,
        severity=severity,
        session=session,
    )


@router.get(
    "/tenant",
    response_model=AlertListResponse,
    summary="List alerts for tenant",
)
async def list_tenant_alerts(
    tenant_id: CurrentTenantId,
    list_use_case: ListAlertsUseCase = Depends(get_list_alerts_use_case),
    project_id: UUID | None = None,
    document_id: UUID | None = None,
    status_filter: str | None = None,
    category: str | None = None,
    severity: str | None = None,
    session: AsyncSession = Depends(get_session),
) -> AlertListResponse:
    result = await list_use_case.execute_for_tenant(
        tenant_id=tenant_id,
        project_id=project_id,
        document_id=document_id,
        status=status_filter,
        category=category,
        severity=severity,
    )
    # Tenant-level dashboards must not keep a historical source flagged as
    # CURRENT after a new document revision supersedes it.
    for own_project in {alert.project_id for alert in result.items}:
        await revalidate_listed_alert_source_bindings(
            session, tenant_id=tenant_id, project_id=own_project,
            alerts=[a for a in result.items if a.project_id == own_project],
        )
        await attach_ocr_quote_boxes(
            session, tenant_id=tenant_id, project_id=own_project,
            alerts=[a for a in result.items if a.project_id == own_project],
        )
    return result


@router.post(
    "/{alert_id}/review",
    response_model=AlertResponse,
    summary="Review alert (approve/reject)",
)
async def review_alert(
    alert_id: UUID,
    request: ReviewAlertRequest,
    tenant_id: CurrentTenantId,
    user_id: CurrentUserId,
    review_use_case: ReviewAlertUseCase = Depends(get_review_alert_use_case),
) -> AlertResponse:
    try:
        return await review_use_case.execute(
            alert_id=alert_id,
            tenant_id=tenant_id,
            user_id=user_id,
            decision=request.decision,
            comment=request.comment,
        )
    except ReviewAlertNotFoundError:
        raise HTTPException(status_code=404, detail="Alert not found")
    except (CoherenceReviewRescoreUnavailable, DeadlineStatusRequired) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except StaleCandidateError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except (FindingReviewerNotAuthorized, ProjectAuthorizationDenied) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from None


@router.post(
    "/bulk-review",
    response_model=BulkOperationResponse,
    summary="Bulk approve/reject alerts",
)
async def bulk_review_alerts(
    request: BulkReviewRequest,
    tenant_id: CurrentTenantId,
    user_id: CurrentUserId,
    use_case: BulkReviewAlertsUseCase = Depends(get_bulk_review_use_case),
) -> BulkOperationResponse:
    try:
        return await use_case.execute(
            alert_ids=request.alert_ids,
            tenant_id=tenant_id,
            user_id=user_id,
            decision=request.decision,
            comment=request.comment,
        )
    except DeadlineStatusRequired as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except BulkReviewPolicyError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post(
    "/{alert_id}/resolve",
    response_model=AlertResponse,
    summary="Resolve alert",
)
async def resolve_alert(
    alert_id: UUID,
    request: ResolveAlertRequest,
    tenant_id: CurrentTenantId,
    user_id: CurrentUserId,
    resolve_use_case: ResolveAlertUseCase = Depends(get_resolve_alert_use_case),
) -> AlertResponse:
    try:
        return await resolve_use_case.execute(
            alert_id=alert_id,
            tenant_id=tenant_id,
            # SECURITY (EPIC-OPS-DOCFLOW Stream C): resolver identity is bound
            # to the authenticated session, never to client-supplied values.
            user_id=user_id,
            resolution=request.resolution,
            root_cause=request.root_cause,
        )
    except DeadlineStatusRequired as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ResolveAlertNotFoundError:
        raise HTTPException(status_code=404, detail="Alert not found")


@router.post(
    "/bulk-resolve",
    response_model=BulkOperationResponse,
    summary="Bulk resolve alerts",
)
async def bulk_resolve_alerts(
    request: BulkResolveRequest,
    tenant_id: CurrentTenantId,
    user_id: CurrentUserId,
    use_case: BulkResolveAlertsUseCase = Depends(get_bulk_resolve_use_case),
) -> BulkOperationResponse:
    return await use_case.execute(
        alert_ids=request.alert_ids,
        tenant_id=tenant_id,
        user_id=user_id,
        resolution=request.resolution,
        root_cause=request.root_cause,
    )


@router.post(
    "/{alert_id}/evidence",
    response_model=EvidenceResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Attach reviewer evidence to alert",
)
async def attach_alert_evidence(
    alert_id: UUID,
    request: AttachEvidenceRequest,
    tenant_id: CurrentTenantId,
    user_id: CurrentUserId,
    use_case: AttachAlertEvidenceUseCase = Depends(get_attach_evidence_use_case),
) -> EvidenceResponse:
    try:
        return await use_case.execute(
            alert_id=alert_id,
            tenant_id=tenant_id,
            user_id=user_id,
            evidence_type=request.type,
            content=request.content,
            source=request.source,
        )
    except EvidenceAlertNotFoundError:
        raise HTTPException(status_code=404, detail="Alert not found")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get(
    "/{alert_id}/history",
    response_model=AlertHistoryResponse,
    summary="Get alert status history",
)
async def get_alert_history(
    alert_id: UUID,
    tenant_id: CurrentTenantId,
    repository: IAlertRepository = Depends(get_alert_repository),
) -> AlertHistoryResponse:
    alert = await repository.get_by_id(alert_id, tenant_id)
    if not alert:
        raise HTTPException(status_code=404, detail="Alert not found")

    history = alert.alert_metadata.get("history", []) if alert.alert_metadata else []
    return AlertHistoryResponse(
        alert_id=str(alert_id),
        items=history,
    )


@router.delete(
    "/{alert_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
    summary="Delete alert",
)
async def delete_alert(
    alert_id: UUID,
    tenant_id: CurrentTenantId,
    repository: IAlertRepository = Depends(get_alert_repository),
) -> None:
    try:
        deleted = await repository.delete(alert_id, tenant_id)
    except DeadlineStatusRequired as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        if str(exc) == "selective_review_decision_required":
            raise HTTPException(status_code=409, detail="Individual selective review decision required") from exc
        raise
    if not deleted:
        raise HTTPException(status_code=404, detail="Alert not found")
    await repository.commit()
