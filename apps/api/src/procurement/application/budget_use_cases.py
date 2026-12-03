"""
Budget Use Cases - TASK-BCK-021
Application layer use cases for Budget API.
"""

from collections.abc import Awaitable, Callable, Mapping
from decimal import Decimal, InvalidOperation
from typing import Any, Literal
from uuid import UUID

import structlog
from pydantic import BaseModel, Field

from src.core.tenants.types import TenantId
from src.procurement.ports.budget_repository import BudgetRepository
from src.temporal.application.project_snapshot_trigger import (
    record_project_event_and_enqueue_snapshot,
)
from src.temporal.domain.project_snapshot import SnapshotTrigger

logger = structlog.get_logger(__name__)


class BudgetItemCreate(BaseModel):
    """DTO for creating a budget item."""

    name: str = Field(..., min_length=1)
    code: str = Field(..., pattern=r"^[A-Z0-9-]+$")
    amount: Decimal = Field(..., ge=0)
    is_baseline_change: bool = False


class BudgetItemUpdate(BaseModel):
    """DTO for updating a budget item."""

    name: str | None = Field(None, min_length=1)
    code: str | None = Field(None, pattern=r"^[A-Z0-9-]+$")
    amount: Decimal | None = Field(None, ge=0)
    is_baseline_change: bool = False


class BudgetItemResponse(BaseModel):
    """DTO for budget item response."""

    id: UUID
    project_id: UUID
    name: str
    code: str
    amount: Decimal

    class Config:
        from_attributes = True


class BudgetSourceLineItemResponse(BaseModel):
    """An original line observed in the project's canonical budget document."""

    document_id: UUID
    revision_id: UUID
    source_locator: str
    unit_sha256: str
    name: str
    amount: Decimal | None = None
    currency: str | None = None
    status: Literal["OBSERVED"] = "OBSERVED"


class BudgetDeclaredTotalResponse(BaseModel):
    """A declared total observed in a canonical budget document revision."""

    document_id: UUID
    revision_id: UUID
    source_locator: str
    unit_sha256: str
    amount: Decimal | None = None
    currency: str | None = None
    status: Literal["OBSERVED"] = "OBSERVED"


class BudgetResponse(BaseModel):
    """DTO for project budget summary."""

    project_id: UUID
    items: list[BudgetItemResponse]
    source_line_items: list[BudgetSourceLineItemResponse] = Field(default_factory=list)
    declared_totals: list[BudgetDeclaredTotalResponse] = Field(default_factory=list)
    total_budget: Decimal = Decimal(0)
    spent_amount: Decimal | None = None
    remaining_budget: Decimal | None = None
    currency: str = "EUR"
    # PC-2a.3 (#897): spend is the sum of the WBS rows' legacy budget_spent field. An approved WBS
    # baseline confers authority on scope only, so this is never Cost authority (kept, qualified).
    spent_amount_source: str = Field(
        default="LEGACY_WBS_BUDGET_SPENT", description="Spend is summed from the WBS rows' legacy budget_spent field."
    )
    spent_amount_cost_authority: bool = Field(
        default=False, description="Always false: WBS budget_spent is not Cost authority (nor remaining_budget)."
    )
    spent_amount_status: Literal["UNKNOWN"] = Field(
        default="UNKNOWN",
        description="Real spend is not available from a Cost-authoritative source.",
    )


class BudgetProjectNotFoundError(ValueError):
    """Avoid revealing whether an absent project belongs to another tenant."""


class GetBudgetUseCase:
    """Use case for getting project budget."""

    def __init__(
        self,
        repository: BudgetRepository,
        *,
        load_budget_source_rows: Callable[..., Awaitable[list[Mapping[str, Any]]]] | None = None,
    ) -> None:
        self.repository: BudgetRepository = repository
        self.load_budget_source_rows = load_budget_source_rows

    async def execute(self, project_id: UUID, tenant_id: TenantId) -> BudgetResponse:
        """Get budget for a project."""
        currency = await self.repository.get_project_currency(project_id, tenant_id)
        if currency is None:
            raise BudgetProjectNotFoundError("Project not found")
        items = await self.repository.get_by_project(project_id, tenant_id)
        total_budget = sum((Decimal(str(item["amount"])) for item in items), Decimal(0))
        source_rows = (
            await self.load_budget_source_rows(project_id=project_id, tenant_id=tenant_id)
            if self.load_budget_source_rows is not None
            else []
        )
        source_line_items, declared_totals = _source_observations(source_rows)

        return BudgetResponse(
            project_id=project_id,
            items=[BudgetItemResponse.model_validate(item) for item in items],
            source_line_items=source_line_items,
            declared_totals=declared_totals,
            total_budget=total_budget,
            currency=currency,
        )


def _source_observations(
    rows: list[Mapping[str, Any]],
) -> tuple[list[BudgetSourceLineItemResponse], list[BudgetDeclaredTotalResponse]]:
    """Project only typed canonical evidence; never promote it into manual budget rows."""
    line_items: list[BudgetSourceLineItemResponse] = []
    declared_totals: list[BudgetDeclaredTotalResponse] = []
    for row in rows:
        payload = row.get("payload")
        if not isinstance(payload, Mapping):
            continue
        common = {
            "document_id": row["document_id"],
            "revision_id": row["revision_id"],
            "source_locator": str(row["source_locator"]),
            "unit_sha256": str(row["unit_sha256"]),
            "amount": _source_amount(payload.get("total")),
            "currency": payload.get("currency") if isinstance(payload.get("currency"), str) else None,
        }
        if payload.get("kind") == "line_item":
            value = payload.get("item") or payload.get("name") or "Partida observada"
            line_items.append(BudgetSourceLineItemResponse(name=str(value), **common))
        elif payload.get("kind") == "declared_total":
            declared_totals.append(BudgetDeclaredTotalResponse(**common))
    return line_items, declared_totals


def _source_amount(value: object) -> Decimal | None:
    if value is None:
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


class CreateBudgetItemUseCase:
    """Use case for creating a budget item."""

    def __init__(self, repository: BudgetRepository) -> None:
        self.repository: BudgetRepository = repository

    async def execute(
        self,
        project_id: UUID,
        tenant_id: TenantId,
        data: BudgetItemCreate,
    ) -> BudgetItemResponse:
        """Create a new budget item."""
        item = await self.repository.create(
            project_id=project_id,
            tenant_id=tenant_id,
            name=data.name,
            code=data.code,
            amount=data.amount,
        )
        response = BudgetItemResponse.model_validate(item)
        if data.is_baseline_change:
            await _record_baseline_change(
                project_id=project_id,
                tenant_id=tenant_id,
                action="created",
                budget_item_id=response.id,
            )
        return response


class UpdateBudgetItemUseCase:
    """Use case for updating a budget item."""

    def __init__(self, repository: BudgetRepository) -> None:
        self.repository: BudgetRepository = repository

    async def execute(
        self,
        item_id: UUID,
        tenant_id: TenantId,
        data: BudgetItemUpdate,
    ) -> BudgetItemResponse:
        """Update an existing budget item."""
        updates = data.model_dump(exclude_unset=True, exclude={"is_baseline_change"})
        item = await self.repository.update(item_id, tenant_id, **updates)
        if not item:
            raise ValueError(f"Budget item {item_id} not found")
        response = BudgetItemResponse.model_validate(item)
        if data.is_baseline_change:
            await _record_baseline_change(
                project_id=response.project_id,
                tenant_id=tenant_id,
                action="updated",
                budget_item_id=response.id,
            )
        return response


class DeleteBudgetItemUseCase:
    """Use case for deleting a budget item."""

    def __init__(self, repository: BudgetRepository) -> None:
        self.repository: BudgetRepository = repository

    async def execute(
        self,
        item_id: UUID,
        tenant_id: TenantId,
        *,
        is_baseline_change: bool = False,
    ) -> bool:
        """Delete a budget item."""
        item = await self.repository.get_by_id(item_id, tenant_id) if is_baseline_change else None
        deleted = await self.repository.delete(item_id, tenant_id)
        if deleted and is_baseline_change and item is not None:
            project_id = item.get("project_id")
            if isinstance(project_id, UUID):
                await _record_baseline_change(
                    project_id=project_id,
                    tenant_id=tenant_id,
                    action="deleted",
                    budget_item_id=item_id,
                )
        return deleted


async def _record_baseline_change(
    *,
    project_id: UUID,
    tenant_id: TenantId,
    action: str,
    budget_item_id: UUID,
) -> None:
    """Record only explicit baseline changes; ordinary budget CRUD is not a baseline."""
    try:
        await record_project_event_and_enqueue_snapshot(
            project_id=project_id,
            tenant_id=tenant_id,
            event_type="baseline.changed",
            payload={"action": action, "budget_item_id": str(budget_item_id)},
            trigger=SnapshotTrigger.BASELINE_CHANGED,
            actor="procurement_budget",
        )
    except Exception:  # noqa: BLE001 - temporal observability must not block a budget mutation.
        logger.warning(
            "baseline_change_snapshot_trigger_failed",
            project_id=str(project_id),
            tenant_id=str(tenant_id),
            budget_item_id=str(budget_item_id),
            exc_info=True,
        )
