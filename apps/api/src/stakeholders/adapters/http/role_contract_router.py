"""D5 project administrator consent and closed role evidence routes."""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from typing import Any
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field

from src.core.database import get_session_with_tenant
from src.core.security import CurrentTenantId, CurrentUserId
from src.stakeholders.adapters.persistence.role_contract_provenance import (
    MAX_CLAUSES,
    RoleContractProvenanceUnavailable,
)
from src.stakeholders.adapters.persistence.role_contract_registry import (
    ActivationReason,
    ContractRevisionSelection,
    RevocationReason,
    RoleContractPermissionRequired,
    RoleContractRegistry,
)
from src.stakeholders.application.role_contract_evidence import ContractRoleEvidence


class _ClosedErrorsRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handle = super().get_route_handler()

        async def safe_handle(request: Request) -> Response:
            try:
                return await handle(request)
            except RequestValidationError:
                # The platform default can echo input values. These routes never do.
                raise HTTPException(422, "invalid_contract_source_request") from None
            except RoleContractPermissionRequired:
                raise HTTPException(404, "contract_source_unavailable") from None
            except RoleContractProvenanceUnavailable:
                raise HTTPException(409, "contract_source_unavailable") from None

        return safe_handle


router = APIRouter(route_class=_ClosedErrorsRoute, tags=["Contract roles"])
_PATH = "/projects/{project_id}/contract-role-source"


class _ClosedInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ReviewedRevision(_ClosedInput):
    document_id: UUID
    revision_id: UUID
    clause_ids: list[UUID] = Field(min_length=1, max_length=MAX_CLAUSES)


class ActivateSource(_ClosedInput):
    reason: ActivationReason
    revisions: list[ReviewedRevision] = Field(min_length=1, max_length=MAX_CLAUSES)


class RevokeSource(_ClosedInput):
    reason: RevocationReason


@router.post(_PATH + "/activation", status_code=204)
async def activate_contract_role_source(
    project_id: UUID,
    tenant_id: CurrentTenantId,
    actor: CurrentUserId,
    payload: ActivateSource,
) -> Response:
    async with get_session_with_tenant(tenant_id) as session:
        await RoleContractRegistry(session).activate(
            tenant_id=tenant_id,
            project_id=project_id,
            actor_id=actor,
            reason=payload.reason,
            selection=tuple(
                ContractRevisionSelection(
                    row.document_id,
                    row.revision_id,
                    tuple(row.clause_ids),
                )
                for row in payload.revisions
            ),
        )
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.post(_PATH + "/revocation", status_code=204)
async def revoke_contract_role_source(
    project_id: UUID,
    tenant_id: CurrentTenantId,
    actor: CurrentUserId,
    payload: RevokeSource,
) -> Response:
    async with get_session_with_tenant(tenant_id) as session:
        await RoleContractRegistry(session).revoke(
            tenant_id=tenant_id,
            project_id=project_id,
            actor_id=actor,
            reason=payload.reason,
        )
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.get(_PATH)
async def list_contract_role_evidence(
    project_id: UUID,
    tenant_id: CurrentTenantId,
    actor: CurrentUserId,
    response: Response,
) -> list[ContractRoleEvidence]:
    response.headers["Cache-Control"] = "no-store"
    async with get_session_with_tenant(tenant_id) as session:
        return list(
            await RoleContractRegistry(session).load(
                tenant_id=tenant_id,
                project_id=project_id,
                actor_id=actor,
            )
        )
