from datetime import date, timedelta
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI

from src.alerts.adapters.http import deadline_router as endpoints
from src.core.security import get_current_tenant_id, get_current_user_id_with_bearer

pytestmark = pytest.mark.asyncio


@pytest.fixture
def api(monkeypatch):
    app = FastAPI()
    app.include_router(endpoints.router)
    project, tenant, actor, deadline = (uuid4() for _ in range(4))
    due = date(2027, 6, 30)
    row = {
        "id": deadline,
        "project_id": project,
        "tenant_id": tenant,
        "title": "Final inspection",
        "due_date": due,
        "unresolved_reason": None,
        "evaluated_as_of": None,
        "user_status": "unconfirmed",
        "schedule_match": {
            "activity_id": str(uuid4()),
            "activity_name": "Final inspection",
            "planned_date": due.isoformat(),
            "confidence": 0.95,
        },
        "revision_id": uuid4(),
        "document_id": uuid4(),
        "clause_id": uuid4(),
        "verified_clause": "3.2",
        "quote": "3.1 Completion date: 30 June 2027.",
        "page": 2,
        "page_end": 2,
    }
    session = AsyncMock()
    app.dependency_overrides.update(
        {
            get_current_tenant_id: lambda: tenant,
            get_current_user_id_with_bearer: lambda: actor,
            endpoints.require_project_in_tenant: lambda: None,
            endpoints.get_session: lambda: session,
        }
    )
    monkeypatch.setattr(endpoints, "current_date", lambda: due)
    return app, row, session, actor


async def test_list_deadlines_and_empty_results(api, monkeypatch):
    app, row, session, _ = api
    list_deadlines = AsyncMock(side_effect=[[], [row]])
    monkeypatch.setattr(endpoints, "list_deadlines", list_deadlines)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://test.invalid"
    ) as client:
        path = f"/projects/{row['project_id']}/deadlines"
        response = await client.get(path)
        assert response.json() == {"items": []}
        response = await client.get(path)
    assert response.status_code == 200
    (result,) = response.json()["items"]
    assert result["display_status"] == "validated_by_c2pro"
    assert result["days_remaining"] == 0
    assert result["severity"] == "critical"
    assert result["forecast_status"] is None
    assert result["evidence"]["quote"] == row["quote"]
    assert result["evidence"]["clause"] == "3.2"
    list_deadlines.assert_called_with(session, row["tenant_id"], row["project_id"], include_verified_clause=True)


async def test_patch_validation_conflict_and_completion(api, monkeypatch):
    app, row, session, actor = api
    monkeypatch.setattr(endpoints, "current_date", lambda: row["due_date"] + timedelta(days=1))
    monkeypatch.setattr(endpoints, "get_deadline", AsyncMock(side_effect=[None, row, row]))
    update = AsyncMock(side_effect=[None, {**row, "user_status": "completed"}])
    monkeypatch.setattr(endpoints, "change_status", update)
    path = f"/projects/{row['project_id']}/deadlines/{row['id']}/status"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://test.invalid"
    ) as client:
        assert (
            await client.patch(path, json={"status": "completed", "comment": "  "})
        ).status_code == 422
        request = {"status": "completed", "comment": "  Acta aprobada "}
        assert (await client.patch(path, json=request)).status_code == 404
        assert (await client.patch(path, json=request)).status_code == 409
        response = await client.patch(path, json=request)
    assert response.status_code == 200
    assert response.json()["display_status"] == "completed"
    assert response.json()["severity"] == "critical"
    assert response.json()["evidence"]["clause"] == "3.2"
    assert response.json()["forecast_status"] is None
    assert response.json()["schedule_match"] is None
    update.assert_called_with(
        session, row, "completed", "Acta aprobada", actor, row["due_date"] + timedelta(days=1),
        include_verified_clause=True,
    )
    session.commit.assert_awaited_once_with()


@pytest.mark.parametrize("forecast", ["on_track", "at_risk"])
@pytest.mark.parametrize(
    ("days", "severity"),
    [(31, "low"), (8, "medium"), (7, "high"), (0, "critical"), (-1, "critical")],
)
async def test_forecast_does_not_change_severity_or_override_overdue(
    api, monkeypatch, forecast, days, severity
):
    app, row, _, _ = api
    monkeypatch.setattr(endpoints, "current_date", lambda: row["due_date"] - timedelta(days=days))
    monkeypatch.setattr(
        endpoints, "list_deadlines", AsyncMock(return_value=[{**row, "user_status": forecast}])
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://test.invalid"
    ) as client:
        response = await client.get(f"/projects/{row['project_id']}/deadlines")
    assert response.status_code == 200
    (result,) = response.json()["items"]
    assert result["severity"] == severity
    assert result["forecast_status"] == forecast
    assert result["display_status"] == ("vencido_sin_confirmar" if days < 0 else forecast)
