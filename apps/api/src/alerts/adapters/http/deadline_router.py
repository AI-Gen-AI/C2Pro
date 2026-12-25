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
    DeadlineRow,
    change_status,
    current_date,
    get_deadline,
    list_deadlines,
)
from src.alerts.domain.contract_deadline import (
    DeadlineStatus,
    deadline_severity,
    thresholds_for_project,
)
from src.alerts.domain.deadline_schedule import (
    DeadlineDisplayStatus,
    DeadlineForecastStatus,
    ScheduleProposal,
    accepts_schedule_proposal,
    deadline_display_status,
    deadline_forecast_status,
    schedule_proposal,
)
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
    clause: str | None = None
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
    severity: AlertSeverity | None = Field(
        description="Gravedad por fecha contractual; independiente del estado manual."
    )
    status: DeadlineStatus
    forecast_status: DeadlineForecastStatus | None = Field(
        description="Previsión manual: en plazo o en riesgo. No cambia la gravedad ni cierra la alerta.",
    )
    proposal: Literal[
        ScheduleProposal.VALIDATED, ScheduleProposal.AT_RISK, ScheduleProposal.UNVALIDATED
    ] = ScheduleProposal.UNVALIDATED
    display_status: DeadlineDisplayStatus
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


def _response(row: DeadlineRow, today: date) -> ContractDeadlineResponse:
    # Read-time precedence remains correct even if daily maintenance is late.
    as_of = max(today, row["evaluated_as_of"] or today)
    due = row["due_date"]
    status = DeadlineStatus(row["user_status"])
    match = (
        DeadlineScheduleMatch.model_validate(row["schedule_match"])
        if row["schedule_match"] and accepts_schedule_proposal(due, as_of)
        else None
    )
    proposal = schedule_proposal(due, as_of, match.planned_date if match else None)
    return ContractDeadlineResponse(
        id=row["id"],
        alert_id=row["id"],
        title=row["title"],
        due_date=due,
        unresolved_reason=row["unresolved_reason"],
        as_of=as_of,
        days_remaining=(due - as_of).days if due else None,
        severity=deadline_severity(due, as_of, thresholds_for_project(row["project_id"])),
        status=status,
        forecast_status=deadline_forecast_status(status),
        proposal=proposal,
        display_status=deadline_display_status(due, as_of, status, proposal),
        schedule_match=match,
        evidence=DeadlineEvidence(
            revision_id=row["revision_id"],
            document_id=row["document_id"],
            clause_id=row["clause_id"],
            clause=row.get("verified_clause"),
            quote=row["quote"],
            page=row["page"],
            page_end=row["page_end"],
        ),
    )


@router.get("/{project_id}/deadlines")
async def get_project_deadlines(
    project_id: UUID,
    tenant_id: CurrentTenantId,
    _project: None = Depends(require_project_in_tenant),
    session: AsyncSession = Depends(get_session),
) -> ContractDeadlineListResponse:
    today = current_date()
    return ContractDeadlineListResponse(
        items=[
            _response(row, today)
            for row in await list_deadlines(session, tenant_id, project_id, include_verified_clause=True)
        ]
    )


@router.patch(
    "/{project_id}/deadlines/{deadline_id}/status",
    responses={
        404: {"description": "Plazo no encontrado"},
        409: {"description": "La revisión contractual ha cambiado"},
    },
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
    today = current_date()
    updated = await change_status(
        session, row, payload.status, payload.comment, user_id, today, include_verified_clause=True
    )
    if updated is None:
        raise HTTPException(409, "La revisión contractual ha cambiado")
    response = _response(updated, today)
    await session.commit()
    return response
