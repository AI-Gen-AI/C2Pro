"""Budget reads keep manual entries separate from canonical source observations."""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

import pytest

from src.procurement.application.budget_use_cases import (
    BudgetProjectNotFoundError,
    GetBudgetUseCase,
)


class _Repository:
    def __init__(self, manual_item: dict[str, object]) -> None:
        self.manual_item = manual_item

    async def get_by_project(self, project_id, tenant_id):  # noqa: ANN001
        return [self.manual_item]

    async def get_project_currency(self, project_id, tenant_id):  # noqa: ANN001
        return "EUR"

    async def get_total_spent_by_project(self, project_id, tenant_id):  # noqa: ANN001
        raise AssertionError("legacy WBS spend must not be presented as authoritative spend")


class _MissingProjectRepository(_Repository):
    async def get_project_currency(self, project_id, tenant_id):  # noqa: ANN001
        return None


@pytest.mark.asyncio
async def test_budget_read_projects_canonical_source_rows_without_promoting_them():
    """Line rows and declared totals remain revision-scoped document observations."""
    requested_project_id = uuid4()
    requested_tenant_id = uuid4()
    document_id = uuid4()
    revision_id = uuid4()
    repository = _Repository({
        "id": uuid4(),
        "project_id": requested_project_id,
        "name": "Reserva manual",
        "code": "MAN-001",
        "amount": Decimal("250.00"),
    })

    async def load_budget_source_rows(*, project_id, tenant_id):  # noqa: ANN001
        assert project_id == requested_project_id
        assert tenant_id == requested_tenant_id
        return [
            {
                "document_id": document_id,
                "revision_id": revision_id,
                "source_locator": "Presupuesto!B7",
                "unit_sha256": "a" * 64,
                "payload": {
                    "kind": "line_item",
                    "item": "Cable de potencia",
                    "total": "125.50",
                    "currency": "EUR",
                },
            },
            {
                "document_id": document_id,
                "revision_id": revision_id,
                "source_locator": "Presupuesto!B18",
                "unit_sha256": "b" * 64,
                "payload": {
                    "kind": "declared_total",
                    "item": "TOTAL DECLARADO",
                    "total": "125.50",
                    "currency": "EUR",
                },
            },
        ]

    result = await GetBudgetUseCase(
        repository,
        load_budget_source_rows=load_budget_source_rows,
    ).execute(requested_project_id, requested_tenant_id)

    assert result.total_budget == Decimal("250.00")
    assert result.items[0].code == "MAN-001"
    assert result.spent_amount is None
    assert result.remaining_budget is None
    assert result.spent_amount_status == "UNKNOWN"
    assert [item.model_dump() for item in result.source_line_items] == [
        {
            "document_id": document_id,
            "revision_id": revision_id,
            "source_locator": "Presupuesto!B7",
            "unit_sha256": "a" * 64,
            "name": "Cable de potencia",
            "amount": Decimal("125.50"),
            "currency": "EUR",
            "status": "OBSERVED",
        }
    ]
    assert [item.model_dump() for item in result.declared_totals] == [
        {
            "document_id": document_id,
            "revision_id": revision_id,
            "source_locator": "Presupuesto!B18",
            "unit_sha256": "b" * 64,
            "amount": Decimal("125.50"),
            "currency": "EUR",
            "status": "OBSERVED",
        }
    ]


@pytest.mark.asyncio
async def test_budget_read_hides_missing_or_foreign_project_before_loading_rows():
    loader_called = False

    async def loader(**kwargs):  # noqa: ANN003
        nonlocal loader_called
        loader_called = True
        return []

    with pytest.raises(BudgetProjectNotFoundError, match="Project not found"):
        await GetBudgetUseCase(
            _MissingProjectRepository({}),
            load_budget_source_rows=loader,
        ).execute(uuid4(), uuid4())

    assert loader_called is False
