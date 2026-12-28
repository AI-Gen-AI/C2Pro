"""Project budget comparison API; independent of legacy budget and procurement."""

import asyncio
from pathlib import Path
from typing import Annotated, cast
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from src.budget_forecast.bc3_ingestion import read_parsed_bc3_budget
from src.budget_forecast.repository import BudgetForecastRepository, RevisionInput
from src.budget_forecast.source import BudgetSourceError, BudgetWorkbook, extract_xlsx_budget
from src.budget_forecast.summary import (
    BudgetForecastSummary,
    BudgetFormat,
    BudgetSelectionRole,
    BudgetSnapshot,
    BudgetSourceExclusion,
    BudgetSourceRef,
    BudgetSourceSelection,
    summarize,
)
from src.core.auth.dependencies import get_current_user
from src.core.auth.models import User
from src.core.database import get_session
from src.core.security import CurrentTenantId, CurrentUserId
from src.documents.adapters.storage.factory import build_storage_service
from src.documents.application.document_source import (
    RevisionSourceError,
    read_verified_revision_file,
)
from src.documents.ports.storage_service import IStorageService

router = APIRouter(prefix="/projects/{project_id}/budget", tags=["budget"])


class BudgetSourceIssue(BaseModel):
    code: str
    locator: str | None = None


class BudgetSourceErrorResponse(BaseModel):
    detail: BudgetSourceIssue


def get_budget_source_storage() -> IStorageService:
    return build_storage_service()


async def _xlsx_workbook(revision: RevisionInput, storage: IStorageService) -> BudgetWorkbook:
    try:
        path = await storage.download_object(revision.blob_key)
        try:
            data = await asyncio.to_thread(read_verified_revision_file, path, revision.blob_hash)
        finally:
            if storage.download_object_is_temporary:
                path.unlink(missing_ok=True)
    except RevisionSourceError as exc:
        raise BudgetSourceError("budget_source_hash_mismatch") from exc
    except FileNotFoundError as exc:
        raise BudgetSourceError("budget_source_blob_unavailable") from exc

    return await asyncio.to_thread(extract_xlsx_budget, data)


async def _snapshot(
    selection: BudgetSourceSelection,
    revision: RevisionInput,
    storage: IStorageService,
    repo: BudgetForecastRepository,
) -> BudgetSnapshot:
    suffix = Path(revision.blob_key).suffix.lower()
    if suffix not in (".xlsx", ".bc3"):
        raise BudgetSourceError("unsupported_budget_source_format")
    if not revision.filename or not revision.filename.strip():
        raise BudgetSourceError("budget_revision_filename_unavailable")
    exclusions: list[BudgetSourceExclusion] = []
    if suffix == ".xlsx":
        workbook = await _xlsx_workbook(revision, storage)
        lines, exclusions = workbook.lines, workbook.exclusions
    else:
        lines = await read_parsed_bc3_budget(
            repo.session,
            tenant_id=repo.scope["tenant_id"],
            project_id=repo.scope["project_id"],
            document_id=selection.document_id,
            revision_id=selection.revision_id,
            blob_hash=revision.blob_hash,
        )
        if not lines:
            raise BudgetSourceError("bc3_parsed_lines_not_available")
    return BudgetSnapshot(
        BudgetSourceRef(
            document_id=selection.document_id,
            revision_id=selection.revision_id,
            file=revision.filename,
            format=cast(BudgetFormat, suffix[1:]),
        ),
        lines,
        exclusions,
    )


Session = Annotated[AsyncSession, Depends(get_session)]


@router.get(
    "/summary",
    operation_id="get_project_budget_forecast_summary",
    response_model=BudgetForecastSummary,
    responses={404: {"description": "Project not found or not in the authenticated tenant."}},
)
async def get_project_budget_forecast_summary(
    project_id: UUID,
    tenant_id: CurrentTenantId,
    _user_id: CurrentUserId,
    session: Session,
) -> BudgetForecastSummary:
    """Read contracted cost, latest selected forecast, and the ten largest deviations."""
    repo = BudgetForecastRepository(session, tenant_id, project_id)
    if not await repo.project_exists():
        raise HTTPException(404, "Project not found")
    snapshots = await repo.snapshots()
    return summarize(project_id, snapshots.get("contracted"), snapshots.get("forecast"))


@router.put(
    "/sources/{role}",
    operation_id="select_project_budget_forecast_source",
    response_model=BudgetForecastSummary,
    responses={
        403: {"description": "Active editor required."},
        404: {
            "description": "Project or exact budget revision not found in the authenticated scope."
        },
        409: {
            "model": BudgetSourceErrorResponse,
            "description": "Revision has no usable budget source.",
        },
    },
)
async def select_project_budget_forecast_source(
    project_id: UUID,
    role: BudgetSelectionRole,
    selection: BudgetSourceSelection,
    tenant_id: CurrentTenantId,
    session: Session,
    user: Annotated[User, Depends(get_current_user)],
    storage: Annotated[IStorageService, Depends(get_budget_source_storage)],
) -> BudgetForecastSummary:
    """Replace one input with the full snapshot of an existing budget document revision."""
    if user.tenant_id != tenant_id or not user.is_active or not user.can_edit:
        raise HTTPException(403, "Budget source selection requires an active editor")
    repo = BudgetForecastRepository(session, tenant_id, project_id)
    if not await repo.project_exists():
        raise HTTPException(404, "Project not found")
    revision = await repo.revision(selection)
    if revision is None:
        raise HTTPException(404, "Budget revision not found")
    try:
        snapshot = await _snapshot(selection, revision, storage, repo)
    except BudgetSourceError as exc:
        raise HTTPException(409, {"code": exc.code, "locator": exc.locator}) from exc
    await repo.replace(role, snapshot, user.id)
    snapshots = await repo.snapshots()
    return summarize(project_id, snapshots.get("contracted"), snapshots.get("forecast"))
