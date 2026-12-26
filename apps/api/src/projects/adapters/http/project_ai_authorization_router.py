"""TS-SEC-AI-EGRESS-001: audited project document-AI authorization API."""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from typing import Any
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict

from src.core.database import get_session_with_tenant
from src.core.security import CurrentTenantId, CurrentUserId
from src.projects.adapters.persistence.project_ai_authorization import (
    ProjectAiAuthorization,
    ProjectAiGrantBusy,
    ProjectAiGrantDenied,
    RevocationReason,
)


class _ClosedErrors(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handle = super().get_route_handler()

        async def guarded(request: Request) -> Response:
            try:
                return await handle(request)
            except RequestValidationError:
                raise HTTPException(422, "invalid_project_ai_authorization_request") from None
            except ProjectAiGrantDenied:
                raise HTTPException(404, "project_ai_authorization_unavailable") from None
            except ProjectAiGrantBusy:
                raise HTTPException(409, "project_ai_authorization_busy_retry") from None

        return guarded


router = APIRouter(route_class=_ClosedErrors, tags=["Project AI authorization"])
_PATH = "/projects/{project_id}/document-ai-authorization"
_NO_STORE = {"Cache-Control": "no-store"}


class GrantProjectAi(BaseModel):
    model_config = ConfigDict(extra="forbid")
    customer_authorization_ref: UUID


class RevokeProjectAi(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: RevocationReason


@router.post(_PATH + "/grant", status_code=204)
async def grant_project_ai(
    project_id: UUID,
    tenant_id: CurrentTenantId,
    actor: CurrentUserId,
    payload: GrantProjectAi,
) -> Response:
    async with get_session_with_tenant(tenant_id) as session:
        await ProjectAiAuthorization(session).record(
            tenant=tenant_id,
            project=project_id,
            actor=actor,
            customer_authorization_ref=payload.customer_authorization_ref,
        )
    return Response(status_code=204, headers=_NO_STORE)


@router.post(_PATH + "/revoke", status_code=204)
async def revoke_project_ai(
    project_id: UUID,
    tenant_id: CurrentTenantId,
    actor: CurrentUserId,
    payload: RevokeProjectAi,
) -> Response:
    async with get_session_with_tenant(tenant_id) as session:
        await ProjectAiAuthorization(session).record(
            tenant=tenant_id, project=project_id, actor=actor, revoked_for=payload.reason
        )
    return Response(status_code=204, headers=_NO_STORE)
