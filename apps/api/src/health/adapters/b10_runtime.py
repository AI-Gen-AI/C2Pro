"""B10 composition for the two tenant-scoped snapshot writers.

Integrated Plazos/Budget data are observations, not approval records. Runtime
must not mint authority from a source selection, proposed schedule match, or
manual alert status. No writer advances a score until the applicable authority
readers are available.
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from src.alerts.adapters.persistence.contract_deadlines import list_deadlines
from src.budget_forecast.repository import BudgetForecastRepository
from src.budget_forecast.summary import summarize
from src.health.adapters.b10_upstream_projection import (
    SourceScope,
    project_budget_summary,
    project_schedule_deadlines,
)
from src.health.application.b10_scoring import B10ScoringService
from src.health.domain.b10 import BudgetComparison, ScheduleComparison


class IntegratedHealthObservations:
    """Read current project observations on the writer's existing session."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def read_schedule(
        self, project_id: UUID, tenant_id: UUID, cutoff: datetime
    ) -> ScheduleComparison | None:
        rows = await list_deadlines(self._session, tenant_id, project_id)
        # Only pass a row shape understood by the projector. The current-row
        # query is not historical approval evidence; no dates enter the score.
        items = [
            {
                "id": row["id"],
                "due_date": row["due_date"],
                "evidence": {
                    name: row[name] for name in ("revision_id", "clause_id", "page", "page_end")
                },
            }
            for row in rows
        ]
        return project_schedule_deadlines(
            {"items": items},
            scope=SourceScope(project_id=project_id, tenant_id=tenant_id),
            authority=None,
            cutoff=cutoff,
        )

    async def read_cost(
        self, project_id: UUID, tenant_id: UUID, cutoff: datetime
    ) -> BudgetComparison | None:
        budget = BudgetForecastRepository(self._session, tenant_id, project_id)
        # Read both roles within the same MVCC statement. A role reselected
        # after the cut-off must be absent, never substituted as past evidence.
        selected = await budget.snapshots(selected_by_cutoff=cutoff)
        if not selected:
            return None
        return project_budget_summary(
            summarize(
                project_id, selected.get("contracted"), selected.get("forecast")
            ).model_dump(),
            scope=SourceScope(project_id=project_id, tenant_id=tenant_id),
            authority=None,
            cutoff=cutoff,
        )


def integrated_b10_scoring(session: AsyncSession) -> B10ScoringService:
    observations = IntegratedHealthObservations(session)
    return B10ScoringService(schedule=observations, cost=observations)
