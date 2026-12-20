"""Contract deadline listing and audited status override."""

from __future__ import annotations

from datetime import date
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.ext.asyncio import AsyncSession

from src.alerts.adapters.http.router import require_project_in_tenant
from src.alerts.adapters.persistence.contract_deadlines import (
    change_status,
    current_date,
    get_deadline,
    list_deadlines,
)
from src.alerts.domain.contract_deadline import DeadlineStatus
from src.alerts.domain.enums import AlertSeverity
from src.core.database import get_session
from src.core.security import CurrentTenantId, CurrentUserId, security_scheme

router = APIRouter(
    prefix="/projects", tags=["contract-deadlines"], dependencies=[Depends(security_scheme)]
)


class DeadlineEvidence(BaseModel):
    revision_id: UUID
    document_id: UUID
    clause_id: UUID
    quote: str
    page: int
    page_end: int


class DeadlineScheduleMatch(BaseModel):
    activity_id: UUID
    activity_name: str
    planned_date: date
    confidence: float = Field(ge=0, le=1)


class ContractDeadlineResponse(BaseModel):
    id: UUID
    alert_id: UUID
    title: str
    source: Literal["contract_clause"] = "contract_clause"
    due_date: date | None
    unresolved_reason: str | None
    as_of: date
    days_remaining: int | None
    severity: AlertSeverity | None
    status: DeadlineStatus
    proposal: Literal["validated_by_c2pro", "at_risk_by_schedule", "unvalidated"] = "unvalidated"
    schedule_match: DeadlineScheduleMatch | None = None
    evidence: DeadlineEvidence


class ContractDeadlineListResponse(BaseModel):
    items: list[ContractDeadlineResponse]


class DeadlineStatusPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: DeadlineStatus
    comment: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def require_comment(self) -> DeadlineStatusPatch:
        if self.comment is not None:
            self.comment = self.comment.strip() or None
        if self.status in {DeadlineStatus.AT_RISK, DeadlineStatus.COMPLETED} and not self.comment:
            raise ValueError("El comentario es obligatorio para en riesgo y cumplido")
        return self


def _response(row) -> ContractDeadlineResponse:
    as_of = row["evaluated_as_of"] or current_date()
    due = row["due_date"]
    return ContractDeadlineResponse(
        id=row["id"],
        alert_id=row["id"],
        title=row["title"],
        due_date=due,
        unresolved_reason=row["unresolved_reason"],
        as_of=as_of,
        days_remaining=(due - as_of).days if due else None,
        severity=row["severity"],
        status=row["user_status"],
        evidence=DeadlineEvidence(
            revision_id=row["revision_id"],
            document_id=row["document_id"],
            clause_id=row["clause_id"],
            quote=row["quote"],
            page=row["page"],
            page_end=row["page_end"],
        ),
    )


@router.get("/{project_id}/deadlines", response_model=ContractDeadlineListResponse)
async def get_project_deadlines(
    project_id: UUID,
    tenant_id: CurrentTenantId,
    _project: None = Depends(require_project_in_tenant),
    session: AsyncSession = Depends(get_session),
) -> ContractDeadlineListResponse:
    return ContractDeadlineListResponse(
        items=[_response(row) for row in await list_deadlines(session, tenant_id, project_id)]
    )


@router.patch(
    "/{project_id}/deadlines/{deadline_id}/status", response_model=ContractDeadlineResponse
)
async def patch_deadline_status(
    project_id: UUID,
    deadline_id: UUID,
    payload: DeadlineStatusPatch,
    tenant_id: CurrentTenantId,
    user_id: CurrentUserId,
    _project: None = Depends(require_project_in_tenant),
    session: AsyncSession = Depends(get_session),
) -> ContractDeadlineResponse:
    row = await get_deadline(session, tenant_id, project_id, deadline_id, lock=True)
    if row is None:
        raise HTTPException(404, "Plazo no encontrado")
    updated = await change_status(
        session, row, payload.status, payload.comment, user_id, current_date()
    )
    if updated is None:
        raise HTTPException(409, "La revisión contractual ha cambiado")
    response = _response(updated)
    await session.commit()
    return response
