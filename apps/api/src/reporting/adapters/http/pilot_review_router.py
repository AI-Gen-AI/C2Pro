"""HTTP adapter for P5 selective contract review exports."""

from __future__ import annotations

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from src.core.auth.dependencies import get_current_user
from src.core.auth.models import User
from src.core.database import get_session_factory
from src.core.tenants.types import TenantId, require_tenant_id
from src.documents.adapters.persistence.models import DocumentORM
from src.modules.hitl.application.project_review_authorization import (
    ProjectAuthorizationDenied,
    ProjectCapability,
    ProjectReviewAuthorizer,
)
from src.projects.adapters.persistence.project_repository import SQLAlchemyProjectRepository
from src.reporting.application.build_journey_export import journey_read_session
from src.reporting.application.build_pilot_review_report import (
    ReviewNotAvailable,
    ReviewReport,
    project_review,
    render_docx,
    render_pdf,
)

router = APIRouter()

PDF = "application/pdf"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


async def load_pilot_review(
    project_id: UUID,
    tenant_id: TenantId,
    user_id: UUID,
    document_id: UUID,
    revision_id: UUID,
) -> ReviewReport:
    # Reuse the exact project alert-list read that powers F1, including B1's
    # selective_reviews. Do not query or fall back to the HITL review queue.
    from src.alerts.adapters.http.router import list_project_alerts
    from src.alerts.adapters.persistence.alert_repository import SqlAlchemyAlertRepository
    from src.alerts.application.use_cases.list_alerts_use_case import ListAlertsUseCase

    async with journey_read_session(get_session_factory(), tenant_id) as session:
        project = await SQLAlchemyProjectRepository(session).get_by_id(project_id, tenant_id)
        if project is None:
            raise HTTPException(404, "Project not found")
        # Authorize before any document or alert read, in the same tenant snapshot.
        try:
            await ProjectReviewAuthorizer(session).require(
                tenant_id=tenant_id,
                user_id=user_id,
                project_id=project.id,
                capability=ProjectCapability.READ_REVIEW,
            )
        except ProjectAuthorizationDenied as exc:
            if exc.visible:
                raise HTTPException(403, "READ_REVIEW on this project is required") from exc
            raise HTTPException(404, "Project not found") from exc
        filename = await session.scalar(
            select(DocumentORM.filename).where(
                DocumentORM.id == document_id,
                DocumentORM.tenant_id == tenant_id,
                DocumentORM.project_id == project_id,
            )
        )
        if filename is None:
            raise HTTPException(404, "Selected review not available")
        snapshot = await list_project_alerts(
            project_id=project_id,
            tenant_id=tenant_id,
            list_use_case=ListAlertsUseCase(SqlAlchemyAlertRepository(session=session)),
            status_filter=None,
            category=None,
            severity=None,
            _project=None,  # Already checked ownership in this read-only snapshot.
            session=session,
        )
        return project_review(
            snapshot.model_dump(mode="json"),
            project=project.name,
            document_id=str(document_id),
            revision_id=str(revision_id),
            document_name=filename,
            project_phase=project.project_phase,
        )


@router.get(
    "/{project_id}/reports/review.{format}",
    summary="Export selected B1 contract review as PDF or Word",
    response_class=Response,
    responses={
        200: {"content": {PDF: {}, DOCX: {}}, "description": "Selected revision review report"},
        403: {"description": "READ_REVIEW on this project is required"},
        404: {"description": "Project or selected selective review not found"},
    },
)
async def export_pilot_review(
    project_id: UUID,
    format: Literal["pdf", "docx"],
    document_id: UUID,
    document_revision_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
) -> Response:
    try:
        report = await load_pilot_review(
            project_id,
            require_tenant_id(current_user.tenant_id),
            current_user.id,
            document_id,
            document_revision_id,
        )
    except ReviewNotAvailable:
        raise HTTPException(404, "Selected review not available") from None
    content = await run_in_threadpool(render_pdf if format == "pdf" else render_docx, report)
    return Response(
        content=content,
        media_type=PDF if format == "pdf" else DOCX,
        headers={
            "Content-Disposition": f'attachment; filename="review-{document_revision_id}.{format}"',
            "Cache-Control": "no-store",
        },
    )
