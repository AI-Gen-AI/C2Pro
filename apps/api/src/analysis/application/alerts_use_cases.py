from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from src.analysis.application.schemas import AlertResponse
from src.analysis.domain.enums import AlertSeverity, AlertStatus, AlertType
from src.analysis.ports.alert_repository import AlertRepository
from src.analysis.ports.types import AlertRecord
from src.core.pagination import Page


class ListAlertsUseCase:
    def __init__(self, repository: AlertRepository) -> None:
        self.repository = repository

    async def execute(
        self,
        *,
        project_id: UUID,
        tenant_id: UUID | None = None,
        alert_type: AlertType | None = None,
        severities: list[AlertSeverity] | None = None,
        statuses: list[AlertStatus] | None = None,
        category: str | None = None,
        cursor: str | None = None,
        limit: int = 20,
    ) -> Page[AlertResponse]:
        source_page = await self.repository.list_for_project(
            project_id=project_id,
            tenant_id=tenant_id,
            alert_type=alert_type,
            severities=severities,
            statuses=statuses,
            category=category,
            cursor=cursor,
            limit=limit,
        )
        return Page[AlertResponse](
            items=[
                AlertResponse.model_validate(alert, from_attributes=True)
                for alert in source_page.items
            ],
            next_cursor=source_page.next_cursor,
            has_more=source_page.has_more,
        )


class GetAlertsStatsUseCase:
    def __init__(self, repository: AlertRepository) -> None:
        self.repository = repository

    async def execute(self, project_id: UUID, tenant_id: UUID | None = None) -> dict[str, int]:
        return await self.repository.get_stats(project_id, tenant_id)


class GetAlertUseCase:
    def __init__(self, repository: AlertRepository) -> None:
        self.repository = repository

    async def execute(self, alert_id: UUID, tenant_id: UUID | None = None) -> AlertRecord:
        alert = await self.repository.get_by_id(alert_id, tenant_id)
        if not alert:
            raise ValueError("alert_not_found")
        return alert


class UpdateAlertStatusUseCase:
    def __init__(self, repository: AlertRepository) -> None:
        self.repository = repository

    async def execute(
        self,
        *,
        alert_id: UUID,
        tenant_id: UUID | None = None,
        status: AlertStatus,
        resolution_notes: str | None = None,
    ) -> AlertRecord:
        alert = await self.repository.get_by_id(alert_id, tenant_id)
        if not alert:
            raise ValueError("alert_not_found")

        from src.analysis.domain.selective_review import marker

        if marker(alert.alert_metadata or {}) is not None:
            raise ValueError("selective_review_decision_required")
        if alert.status != AlertStatus.OPEN:
            raise ValueError(f"cannot_update_{alert.status.value}")

        if status not in {AlertStatus.RESOLVED, AlertStatus.DISMISSED, AlertStatus.ACKNOWLEDGED}:
            raise ValueError("invalid_status")

        alert.status = status

        if status in {AlertStatus.RESOLVED, AlertStatus.DISMISSED}:
            # alerts.resolved_at is TIMESTAMP WITHOUT TIME ZONE: store naive UTC (see AlertGeneratorService).
            alert.resolved_at = datetime.now(UTC).replace(tzinfo=None)
            if resolution_notes:
                alert.resolution_notes = resolution_notes

        await self.repository.update(alert)
        await self.repository.commit()
        await self.repository.refresh(alert)
        return alert


class DeleteAlertUseCase:
    def __init__(self, repository: AlertRepository) -> None:
        self.repository = repository

    async def execute(self, alert_id: UUID, tenant_id: UUID | None = None) -> None:
        deleted = await self.repository.delete(alert_id, tenant_id)
        if not deleted:
            raise ValueError("alert_not_found")
        await self.repository.commit()
