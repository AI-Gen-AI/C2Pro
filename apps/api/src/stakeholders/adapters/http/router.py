"""
HTTP adapter (FastAPI router) for the Stakeholders module.
"""
from __future__ import annotations

from uuid import UUID

import structlog
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.auth.dependencies import get_current_user
from src.core.auth.models import User
from src.core.database import get_session
from src.core.repositories import get_document_repository as get_core_document_repository
from src.core.security import CurrentTenantId, CurrentUserId
from src.documents.ports.document_repository import IDocumentRepository
from src.stakeholders.adapters.persistence.sqlalchemy_stakeholder_repository import (
    SqlAlchemyStakeholderRepository,
)
from src.stakeholders.application.create_stakeholder_use_case import CreateStakeholderUseCase
from src.stakeholders.application.delete_stakeholder_use_case import DeleteStakeholderUseCase
from src.stakeholders.application.dtos import (
    StakeholderCreateRequest,
    StakeholderResponseOut,
    StakeholderUpdateRequest,
)
from src.stakeholders.application.helpers import score_from_metadata
from src.stakeholders.application.list_project_stakeholders_use_case import (
    ListProjectStakeholdersUseCase,
)
from src.stakeholders.application.update_stakeholder_use_case import UpdateStakeholderUseCase
from src.stakeholders.domain.models import Stakeholder

logger = structlog.get_logger()

router = APIRouter(
    prefix="/stakeholders",
    tags=["Stakeholders"],
    responses={404: {"description": "Not Found"}},
)


def get_repository(db: AsyncSession = Depends(get_session)) -> SqlAlchemyStakeholderRepository:
    return SqlAlchemyStakeholderRepository(session=db)

def get_list_use_case(
    repo: SqlAlchemyStakeholderRepository = Depends(get_repository),
) -> ListProjectStakeholdersUseCase:
    return ListProjectStakeholdersUseCase(repository=repo)


def get_create_use_case(
    repo: SqlAlchemyStakeholderRepository = Depends(get_repository),
    document_repository: IDocumentRepository = Depends(get_core_document_repository),
) -> CreateStakeholderUseCase:
    return CreateStakeholderUseCase(
        repository=repo,
        document_repository=document_repository,
    )


def get_update_use_case(
    repo: SqlAlchemyStakeholderRepository = Depends(get_repository),
    document_repository: IDocumentRepository = Depends(get_core_document_repository),
) -> UpdateStakeholderUseCase:
    return UpdateStakeholderUseCase(
        repository=repo,
        document_repository=document_repository,
    )


def get_delete_use_case(
    repo: SqlAlchemyStakeholderRepository = Depends(get_repository),
) -> DeleteStakeholderUseCase:
    return DeleteStakeholderUseCase(repository=repo)


def require_stakeholder_editor(
    tenant_id: CurrentTenantId,
    actor: User = Depends(get_current_user),
) -> None:
    """Escribir en los stakeholders es editar el proyecto: un lector no puede.

    Mismo contrato `User.can_edit` que el resto de escrituras (presupuesto,
    documentos, compras, RACI), para que el rol de sólo lectura no gane aquí un
    permiso que no tiene en ninguna otra parte. La cuenta tiene que ser del
    tenant de la petición: escribir en otro tenant no es un caso legítimo.
    """

    if actor.tenant_id != tenant_id or not actor.is_active or not actor.can_edit:
        raise HTTPException(403, "Editing stakeholders requires a project editor")


@router.get(
    "/projects/{project_id}",
    response_model=list[StakeholderResponseOut],
    summary="List stakeholders for a project",
)
async def list_project_stakeholders(
    project_id: UUID,
    tenant_id: CurrentTenantId,
    _user_id: CurrentUserId,
    list_use_case: ListProjectStakeholdersUseCase = Depends(get_list_use_case),
) -> list[StakeholderResponseOut]:
    stakeholders, _ = await list_use_case.execute(
        project_id=project_id,
        tenant_id=tenant_id,
    )
    return [_to_response(stakeholder) for stakeholder in stakeholders]


@router.post(
    "/projects/{project_id}",
    response_model=StakeholderResponseOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_stakeholder_editor)],
    summary="Create stakeholder manually",
)
async def create_project_stakeholder(
    project_id: UUID,
    payload: StakeholderCreateRequest,
    _tenant_id: CurrentTenantId,
    user_id: CurrentUserId,
    create_use_case: CreateStakeholderUseCase = Depends(get_create_use_case),
) -> StakeholderResponseOut:
    if payload.stakeholder_metadata is not None and not isinstance(
        payload.stakeholder_metadata, dict
    ):
        raise HTTPException(status_code=400, detail="stakeholder_metadata must be a dict")

    try:
        stakeholder = await create_use_case.execute(
            project_id=project_id, user_id=user_id, payload=payload, tenant_id=_tenant_id
        )
    except ValueError as exc:
        reason = str(exc)
        if reason == "source_clause_id_not_found":
            raise HTTPException(status_code=400, detail="source_clause_id not found")
        if reason == "project_not_found":
            raise HTTPException(status_code=404, detail="project not found")
        raise
    logger.info(
        "stakeholder_created",
        project_id=str(project_id),
        stakeholder_id=str(stakeholder.id),
        user_id=str(user_id),
    )
    return _to_response(stakeholder)


@router.patch(
    "/{stakeholder_id}",
    response_model=StakeholderResponseOut,
    dependencies=[Depends(require_stakeholder_editor)],
    summary="Update stakeholder",
)
async def update_stakeholder(
    stakeholder_id: UUID,
    payload: StakeholderUpdateRequest,
    _tenant_id: CurrentTenantId,
    user_id: CurrentUserId,
    update_use_case: UpdateStakeholderUseCase = Depends(get_update_use_case),
) -> StakeholderResponseOut:
    if payload.stakeholder_metadata is not None and not isinstance(
        payload.stakeholder_metadata, dict
    ):
        raise HTTPException(status_code=400, detail="stakeholder_metadata must be a dict")

    try:
        stakeholder = await update_use_case.execute(
            stakeholder_id=stakeholder_id, user_id=user_id, payload=payload, tenant_id=_tenant_id
        )
    except ValueError as exc:
        reason = str(exc)
        if reason == "source_clause_id_not_found":
            raise HTTPException(status_code=400, detail="source_clause_id not found")
        if reason == "stakeholder_not_found":
            raise HTTPException(status_code=404, detail="stakeholder not found")
        raise

    return _to_response(stakeholder)


@router.delete(
    "/{stakeholder_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
    dependencies=[Depends(require_stakeholder_editor)],
    summary="Delete stakeholder",
)
async def delete_stakeholder(
    stakeholder_id: UUID,
    tenant_id: CurrentTenantId,
    _user_id: CurrentUserId,
    delete_use_case: DeleteStakeholderUseCase = Depends(get_delete_use_case),
) -> None:
    try:
        await delete_use_case.execute(stakeholder_id=stakeholder_id, tenant_id=tenant_id)
    except ValueError as exc:
        if str(exc) == "stakeholder_not_found":
            raise HTTPException(status_code=404, detail="stakeholder not found")
        raise
    return None


def _to_response(stakeholder: Stakeholder) -> StakeholderResponseOut:
    metadata = stakeholder.stakeholder_metadata or {}
    return StakeholderResponseOut(
        id=stakeholder.id,
        project_id=stakeholder.project_id,
        name=stakeholder.name,
        role=stakeholder.role,
        company=stakeholder.organization,
        department=stakeholder.department,
        email=stakeholder.email,
        phone=stakeholder.phone,
        power_level=stakeholder.power_level,
        interest_level=stakeholder.interest_level,
        quadrant=stakeholder.quadrant,
        source_clause_id=stakeholder.source_clause_id,
        power_score=score_from_metadata(metadata, "power_score", stakeholder.power_level),
        interest_score=score_from_metadata(metadata, "interest_score", stakeholder.interest_level),
    )
