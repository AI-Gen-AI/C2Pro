"""TS-SEC-AI-EGRESS-001: audited project document-AI authorization API."""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict

from src.core.auth.dependencies import get_current_user
from src.core.auth.models import User
from src.core.database import get_session_with_tenant
from src.core.security import CurrentTenantId, CurrentUserId
from src.projects.adapters.persistence.project_ai_authorization import (
    ProjectAiAuthorization,
    ProjectAiGrantBusy,
    ProjectAiGrantDenied,
    RevocationReason,
)
from src.projects.adapters.persistence.project_synthetic_declaration import (
    project_has_customer_authorization_history,
    read_project_synthetic_declaration,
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


def effective_consent(
    last_kind: str | None,
    last_reference: object,
    valid_ids: set[str],
    *,
    synthetic_exempt: bool = False,
) -> str:
    """The consent state the screen shows, derived from the append-only decisions.

    ``synthetic``: the project is declared synthetic and has no customer authorization history, so
    its documents are sent without a customer authorization (ADR-038). The mark stops applying as
    soon as the project has one, so a revocation recorded after it shows as ``revoked``.
    ``never``: no decision recorded. ``revoked``: the last decision is a revocation.
    ``granted``: the last decision is a grant whose customer authorization is valid right now.
    ``expired``: the grant stands but its authorization is no longer valid, so nothing is sent.
    """
    if synthetic_exempt:
        return "synthetic"
    if last_kind is None:
        return "never"
    if last_kind == "revoke":
        return "revoked"
    if last_reference is not None and str(last_reference) in valid_ids:
        return "granted"
    return "expired"


router = APIRouter(route_class=_ClosedErrors, tags=["Project AI authorization"])
_PATH = "/projects/{project_id}/document-ai-authorization"
_NO_STORE = {"Cache-Control": "no-store"}


class ProjectAiAuthorizationView(BaseModel):
    """Read-only consent state. Identifiers, labels and instants only: no evidence text, no secrets."""

    model_config = ConfigDict(extra="forbid")
    project_id: UUID
    effective: str
    last_decision_kind: str | None = None
    last_decision_at: str | None = None
    last_decision_authorization_ref: UUID | None = None
    caller_is_project_ai_admin: bool
    available_authorizations: list[dict[str, str]] = []
    assigned_admins: int = 0
    # A project declared synthetic/test does not need the customer authorization (ADR-038). The
    # mark is audited; who set it is shown only to the project's AI administrators, like the
    # evidence locators.
    synthetic_declared: bool = False
    synthetic_declared_at: str | None = None
    synthetic_declared_by: str | None = None


class GrantProjectAi(BaseModel):
    model_config = ConfigDict(extra="forbid")
    customer_authorization_ref: UUID


class RevokeProjectAi(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: RevocationReason


@router.get(_PATH, response_model=ProjectAiAuthorizationView)
async def read_project_ai_authorization(
    project_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
) -> ProjectAiAuthorizationView:
    """The project's AI consent state, as the administration screen needs it.

    ``effective`` is derived, never stored: ``never`` when no decision exists, ``granted`` when the
    last decision is a grant whose customer authorization is still valid, ``revoked`` after a
    revocation, ``expired`` when the grant's authorization is no longer valid, and ``synthetic``
    when the project is declared synthetic and has no customer authorization history, so its
    documents need nothing from the client (ADR-038). An unknown project answers 404 rather than
    disclosing whether it exists in another tenant.
    """
    from sqlalchemy import text

    tenant_id = current_user.tenant_id
    caller = current_user.id
    async with get_session_with_tenant(tenant_id) as session:
        # Same access rule as every other project route: the project must exist in the caller's
        # tenant, otherwise 404 without disclosing whether it exists elsewhere.
        project_exists = await session.scalar(
            text("SELECT 1 FROM public.projects WHERE tenant_id = :tenant AND id = :project"),
            {"tenant": tenant_id, "project": project_id},
        )
        if project_exists is None:
            raise HTTPException(404, "project_ai_authorization_unavailable")

        last = (
            await session.execute(
                text(
                    """
                    SELECT kind, decided_at, customer_authorization_ref
                    FROM public.project_ai_authorization_events
                    WHERE tenant_id = :tenant AND project_id = :project
                    ORDER BY project_sequence DESC
                    LIMIT 1
                    """
                ),
                {"tenant": tenant_id, "project": project_id},
            )
        ).first()

        available = (
            await session.execute(
                text(
                    """
                    SELECT id, evidence_locator, valid_from, valid_until
                    FROM public.project_ai_customer_authorizations
                    WHERE tenant_id = :tenant AND project_id = :project
                      AND revoked_at IS NULL
                      AND valid_from <= clock_timestamp() AND clock_timestamp() < valid_until
                    ORDER BY valid_until ASC
                    """
                ),
                {"tenant": tenant_id, "project": project_id},
            )
        ).all()

        is_admin = await session.scalar(
            text(
                """
                SELECT 1 FROM public.project_ai_admin_assignments
                WHERE tenant_id = :tenant AND project_id = :project AND user_id = :actor
                """
            ),
            {"tenant": tenant_id, "project": project_id, "actor": caller},
        )
        admins = await session.scalar(
            text(
                "SELECT count(*) FROM public.project_ai_admin_assignments "
                "WHERE tenant_id = :tenant AND project_id = :project"
            ),
            {"tenant": tenant_id, "project": project_id},
        )
        synthetic = await read_project_synthetic_declaration(session, tenant_id, project_id)
        synthetic_exempt = (
            synthetic.declared
            and not await project_has_customer_authorization_history(
                session, tenant_id, project_id
            )
        )

    is_project_ai_admin = is_admin is not None
    available_ids = {str(row[0]) for row in available}
    effective = effective_consent(
        last[0] if last is not None else None,
        last[2] if last is not None else None,
        available_ids,
        synthetic_exempt=synthetic_exempt,
    )

    return ProjectAiAuthorizationView(
        project_id=project_id,
        effective=effective,
        last_decision_kind=last[0] if last is not None else None,
        last_decision_at=last[1].isoformat() if last is not None and last[1] is not None else None,
        # The evidence locators name where the customer's agreement is filed: only the project's AI
        # administrators see them. Everyone else gets the state, the decision and its date, but no
        # reference and an empty list.
        last_decision_authorization_ref=(
            last[2] if last is not None and is_project_ai_admin else None
        ),
        caller_is_project_ai_admin=is_project_ai_admin,
        available_authorizations=[] if not is_project_ai_admin else [
            {
                "id": str(row[0]),
                "evidence_locator": row[1],
                "valid_from": row[2].isoformat(),
                "valid_until": row[3].isoformat(),
            }
            for row in available
        ],
        assigned_admins=int(admins or 0),
        synthetic_declared=synthetic.declared,
        synthetic_declared_at=(
            synthetic.declared_at.isoformat()
            if synthetic.declared and synthetic.declared_at is not None
            else None
        ),
        synthetic_declared_by=(
            synthetic.operator_identity
            if synthetic.declared and is_project_ai_admin
            else None
        ),
    )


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
