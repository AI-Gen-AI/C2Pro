"""TS-UD-HEALTH-B10-002: per-dimension tenant-scoped trusted evidence ports.

Adapters must only return evidence published for the requested project, tenant
and cut-off. A current document, tentative match, risk candidate or subtotal is
not automatically an approved baseline, validated comparable source, or result.
An adapter that cannot verify those prerequisites returns incomplete evidence.
"""

from datetime import datetime
from typing import Protocol
from uuid import UUID

from src.health.domain.b10 import (
    BudgetComparison,
    ContractReview,
    DeliverablesRegister,
    ScheduleComparison,
)


class ScheduleSource(Protocol):
    async def read_schedule(
        self,
        project_id: UUID,
        tenant_id: UUID,
        cutoff: datetime,
    ) -> ScheduleComparison | None: ...


class CostSource(Protocol):
    async def read_cost(
        self,
        project_id: UUID,
        tenant_id: UUID,
        cutoff: datetime,
    ) -> BudgetComparison | None: ...


class DeliverablesSource(Protocol):
    async def read_deliverables(
        self,
        project_id: UUID,
        tenant_id: UUID,
        cutoff: datetime,
    ) -> DeliverablesRegister | None: ...


class ContractSource(Protocol):
    async def read_contract(
        self,
        project_id: UUID,
        tenant_id: UUID,
        cutoff: datetime,
    ) -> ContractReview | None: ...
