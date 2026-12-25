"""TS-JV1-RACI-ROW-001: unit-of-work contract for the Phase 2 operational RACI row."""

from __future__ import annotations

from contextlib import AbstractAsyncContextManager
from typing import Protocol
from uuid import UUID

from src.core.tenants.types import TenantId
from src.stakeholders.domain.operational_raci_row import OperationalRaciRow, OperationalRaciTarget


class LockedOperationalRaciRow(Protocol):
    """All operations apply to the scoped target in the surrounding transaction."""

    async def may_edit(self, user_id: UUID) -> bool:
        """Check the authenticated human's current project write permission."""
        ...

    async def current_target_revision(self) -> UUID | None:
        """Return its approved WBS baseline or verified obligation revision, or None when not current."""
        ...

    async def read(self) -> OperationalRaciRow | None:
        """Read the current operational row (absent is revision 0)."""
        ...

    async def registered_role_ids(self, role_ids: frozenset[UUID]) -> frozenset[UUID]:
        """Read once in scope, excluding pending role proposals and retired roles."""
        ...

    async def write(self, row: OperationalRaciRow) -> None:
        """Stage the whole row and its verification data without committing."""
        ...


class OperationalRaciRepository(Protocol):
    def edit(
        self, *, tenant_id: TenantId, project_id: UUID, target: OperationalRaciTarget
    ) -> AbstractAsyncContextManager[LockedOperationalRaciRow]:
        """Serialize for scope + target even when the row is missing, then commit or roll back.

        Keep approval/retirement, role eligibility and the row write consistent through commit.
        A tenant/project miss must not disclose the existence of a target elsewhere.
        """
        ...
