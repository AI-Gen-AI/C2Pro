from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI

from src.alerts.adapters.http import router as endpoints
from src.alerts.application.use_cases.bulk_resolve_alerts_use_case import BulkResolveAlertsUseCase
from src.alerts.application.use_cases.bulk_review_alerts_use_case import BulkReviewAlertsUseCase
from src.alerts.application.use_cases.resolve_alert_use_case import ResolveAlertUseCase
from src.alerts.application.use_cases.review_alert_use_case import ReviewAlertUseCase
from src.alerts.domain.contract_deadline import CONTRACT_DEADLINE_RULE_ID, DeadlineStatusRequired
from src.alerts.domain.enums import AlertSeverity, AlertStatus, ApprovalStatus
from src.alerts.domain.models import Alert
from src.core.security import get_current_tenant_id, get_current_user_id_with_bearer


@pytest.fixture
def alert_and_repository():
    alert = Alert(
        id=uuid4(),
        project_id=uuid4(),
        severity=AlertSeverity.CRITICAL,
        category="schedule",
        status=AlertStatus.OPEN,
        approval_status=ApprovalStatus.PENDING,
        rule_id=CONTRACT_DEADLINE_RULE_ID,
        title="Synthetic deadline",
        description="Completion date: 30 June 2027.",
    )
    repo = AsyncMock()
    repo.get_by_id.return_value = alert
    return alert, repo


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["resolve", "reject", "bulk_review", "delete"])
async def test_generic_alert_endpoints_cannot_close_a_contractual_deadline(
    alert_and_repository, operation
):
    alert, repo = alert_and_repository
    app = FastAPI()
    app.include_router(endpoints.router)
    app.dependency_overrides.update(
        {
            get_current_tenant_id: lambda: uuid4(),
            get_current_user_id_with_bearer: lambda: uuid4(),
            endpoints.get_resolve_alert_use_case: lambda: ResolveAlertUseCase(repo),
            endpoints.get_review_alert_use_case: lambda: ReviewAlertUseCase(repo),
            endpoints.get_bulk_review_use_case: lambda: BulkReviewAlertsUseCase(repo),
            endpoints.get_alert_repository: lambda: repo,
        }
    )
    repo.delete.side_effect = DeadlineStatusRequired()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://test.invalid"
    ) as client:
        if operation == "resolve":
            result = await client.post(
                f"/alerts/{alert.id}/resolve", json={"resolution": "Manual closure"}
            )
        elif operation == "reject":
            result = await client.post(
                f"/alerts/{alert.id}/review", json={"decision": "reject", "comment": "Reason"}
            )
        elif operation == "bulk_review":
            result = await client.post(
                "/alerts/bulk-review",
                json={"alert_ids": [str(alert.id)], "decision": "reject", "comment": "Reason"},
            )
        else:
            result = await client.delete(f"/alerts/{alert.id}")
    assert result.status_code == 409
    assert "Cumplido" in result.json()["detail"]
    assert alert.status == AlertStatus.OPEN
    repo.save.assert_not_awaited()
    repo.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_bulk_resolve_reports_contractual_deadlines_kept_open(alert_and_repository):
    alert, repo = alert_and_repository
    result = await BulkResolveAlertsUseCase(ResolveAlertUseCase(repo)).execute(
        [str(alert.id)], uuid4(), uuid4(), "Manual closure"
    )
    assert result.processed_count == 0
    assert "Alertas de plazo sin cerrar: 1." in result.warning
    assert alert.status == AlertStatus.OPEN
    repo.save.assert_not_awaited()
    repo.commit.assert_not_awaited()
