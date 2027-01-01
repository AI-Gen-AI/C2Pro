"""
Budget API integration tests for the live project budget alias.
Test Suite ID: TS-I9-PROC-BUDGET-001
"""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import select

from src.config import settings
from src.core.auth.models import UserRole
from src.procurement.adapters.persistence.models import BudgetItemORM
from src.projects.adapters.persistence.models import ProjectORM

API_PREFIX = "/api/v1/projects"


@pytest_asyncio.fixture
async def test_project(db, test_tenant):
    """Create a project in the authenticated tenant for budget API tests."""
    project = ProjectORM(
        id=uuid4(),
        tenant_id=test_tenant.id,
        name="Budget API Project",
        code=f"BUD-{uuid4().hex[:6]}",
        currency="GBP",
    )
    db.add(project)
    await db.commit()
    await db.refresh(project)
    return project


@pytest_asyncio.fixture
async def another_tenant_project(db, test_tenant_2):
    """Create a project owned by a different tenant."""
    project = ProjectORM(
        id=uuid4(),
        tenant_id=test_tenant_2.id,
        name="Other Tenant Project",
        code=f"OTH-{uuid4().hex[:6]}",
    )
    db.add(project)
    await db.commit()
    await db.refresh(project)
    return project


async def _add_budget_item(
    db,
    *,
    project_id,
    name: str,
    code: str,
    amount: Decimal,
) -> BudgetItemORM:
    """Seed a procurement budget item directly for read-path integration tests."""
    item = BudgetItemORM(
        project_id=project_id,
        name=name,
        code=code,
        amount=amount,
    )
    db.add(item)
    await db.commit()
    await db.refresh(item)
    return item


class TestBudgetAPI:
    """Integration coverage for the active project budget endpoint."""

    @pytest.mark.asyncio
    async def test_get_budget_reads_procurement_budget_items(
        self, client, db, test_project, get_auth_headers
    ):
        """GET /projects/{id}/budget should aggregate from procurement_budget_items."""
        await _add_budget_item(
            db,
            project_id=test_project.id,
            name="Steel Towers",
            code="BUD-001",
            amount=Decimal("100000.00"),
        )

        response = await client.get(
            f"{API_PREFIX}/{test_project.id}/budget",
            headers=get_auth_headers(),
        )

        assert response.status_code == 200
        payload = response.json()
        assert payload["project_id"] == str(test_project.id)
        assert payload["total_budget"] == "100000.00"
        assert payload["remaining_budget"] is None
        assert payload["spent_amount"] is None

    @pytest.mark.asyncio
    async def test_budget_respects_tenant_isolation(
        self, client, db, another_tenant_project, get_auth_headers
    ):
        """Budget alias should not expose projects owned by another tenant."""
        await _add_budget_item(
            db,
            project_id=another_tenant_project.id,
            name="Tenant 2 Item",
            code="T2-001",
            amount=Decimal("10000.00"),
        )

        response = await client.get(
            f"{API_PREFIX}/{another_tenant_project.id}/budget",
            headers=get_auth_headers(),
        )

        assert response.status_code == 404

    @pytest.mark.asyncio
    async def test_budget_hides_missing_project_as_not_found(self, client, get_auth_headers):
        """TS-I9-PROC-BUDGET-001: unknown projects return the same 404 as foreign projects."""
        response = await client.get(
            f"{API_PREFIX}/{uuid4()}/budget",
            headers=get_auth_headers(),
        )

        assert response.status_code == 404

    @pytest.mark.asyncio
    async def test_budget_total_calculation_is_correct(
        self, client, db, test_project, get_auth_headers
    ):
        """Total budget should be the sum of all procurement budget items."""
        await _add_budget_item(
            db,
            project_id=test_project.id,
            name="Item 1",
            code="T1-001",
            amount=Decimal("10000.00"),
        )
        await _add_budget_item(
            db,
            project_id=test_project.id,
            name="Item 2",
            code="T1-002",
            amount=Decimal("20000.00"),
        )

        response = await client.get(
            f"{API_PREFIX}/{test_project.id}/budget",
            headers=get_auth_headers(),
        )

        assert response.status_code == 200
        payload = response.json()
        assert payload["total_budget"] == "30000.00"
        assert payload["remaining_budget"] is None

    @pytest.mark.asyncio
    async def test_budget_crud_http_smoke_is_available_when_rfq_is_disabled(
        self, client, test_project, get_auth_headers
    ):
        """The unconditional Budget contract keeps its own routes while RFQ remains disabled."""
        assert settings.feature_rfq_generation is False
        headers = get_auth_headers()

        created = await client.post(
            f"{API_PREFIX}/{test_project.id}/budget/items",
            headers=headers,
            json={"name": "Cable reserve", "code": "MAN-001", "amount": "250.00"},
        )
        assert created.status_code == 201
        item = created.json()
        assert item["code"] == "MAN-001"
        assert item["amount"] == "250.00"

        first_read = await client.get(f"{API_PREFIX}/{test_project.id}/budget", headers=headers)
        assert first_read.status_code == 200
        assert first_read.json() == {
            "project_id": str(test_project.id),
            "items": [item],
            "source_line_items": [],
            "declared_totals": [],
            "total_budget": "250.00",
            "spent_amount": None,
            "remaining_budget": None,
            "currency": "GBP",
            "spent_amount_source": "UNKNOWN_NO_COST_AUTHORITY",
            "spent_amount_cost_authority": False,
            "spent_amount_status": "UNKNOWN",
        }

        updated = await client.patch(
            f"/api/v1/budget/items/{item['id']}",
            headers=headers,
            json={"code": "MAN-002", "amount": "275.50"},
        )
        assert updated.status_code == 200
        assert updated.json()["code"] == "MAN-002"
        assert updated.json()["amount"] == "275.50"

        second_read = await client.get(f"{API_PREFIX}/{test_project.id}/budget", headers=headers)
        assert second_read.status_code == 200
        assert second_read.json()["items"] == [updated.json()]
        assert second_read.json()["total_budget"] == "275.50"

        deleted = await client.delete(f"/api/v1/budget/items/{item['id']}", headers=headers)
        assert deleted.status_code == 204
        final_read = await client.get(f"{API_PREFIX}/{test_project.id}/budget", headers=headers)
        assert final_read.status_code == 200
        assert final_read.json()["items"] == []
        assert final_read.json()["total_budget"] == "0"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("role", [UserRole.VIEWER, UserRole.API], ids=["viewer", "api"])
    async def test_budget_write_denies_non_editors_without_mutation(
        self, client, db, test_project, test_user, get_auth_headers, role
    ):
        test_user.role = role
        await db.commit()

        response = await client.post(
            f"{API_PREFIX}/{test_project.id}/budget/items",
            headers=get_auth_headers(test_user),
            json={"name": "Blocked", "code": "DENY-001", "amount": "1.00"},
        )

        assert response.status_code == 403
        persisted = await db.execute(
            select(BudgetItemORM).where(BudgetItemORM.project_id == test_project.id)
        )
        assert persisted.scalars().all() == []

    @pytest.mark.asyncio
    async def test_budget_write_rejects_inactive_user_before_any_mutation(
        self, client, db, test_project, test_user, get_auth_headers
    ):
        test_user.is_active = False
        await db.commit()

        response = await client.post(
            f"{API_PREFIX}/{test_project.id}/budget/items",
            headers=get_auth_headers(test_user),
            json={"name": "Blocked", "code": "DENY-002", "amount": "1.00"},
        )

        # Authentication rejects inactive accounts before the route guard can run.
        assert response.status_code == 401
        persisted = await db.execute(
            select(BudgetItemORM).where(BudgetItemORM.project_id == test_project.id)
        )
        assert persisted.scalars().all() == []

    @pytest.mark.asyncio
    async def test_budget_item_tenant_isolation_returns_not_found_without_mutation(
        self, client, db, test_project, test_user_2, test_tenant_2, get_auth_headers
    ):
        item = await _add_budget_item(
            db,
            project_id=test_project.id,
            name="Owner only",
            code="OWN-001",
            amount=Decimal("75.00"),
        )

        response = await client.patch(
            f"/api/v1/budget/items/{item.id}",
            headers=get_auth_headers(test_user_2, test_tenant_2),
            json={"amount": "99.00"},
        )

        assert response.status_code == 404
        await db.refresh(item)
        assert item.amount == Decimal("75.00")
