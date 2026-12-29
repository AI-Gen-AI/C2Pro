"""TS-JV1-RACI-ROW-001: replace one operational row without using the legacy cell PUT."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from src.core.tenants.types import require_tenant_id
from src.stakeholders.domain.operational_raci_row import (
    OperationalRaciCell,
    OperationalRaciRow,
    OperationalRaciTarget,
    RaciRowRejected,
    ValidRaciCells,
)
from src.stakeholders.ports.operational_raci_repository import OperationalRaciRepository


class ReplaceOperationalRaciRow:
    def __init__(self, repository: OperationalRaciRepository) -> None:
        self._repository = repository

    async def execute(
        self,
        *,
        tenant_id: UUID,
        project_id: UUID,
        user_id: UUID,
        target: OperationalRaciTarget,
        expected_revision: int,
        expected_target_revision_id: UUID,
        cells: tuple[OperationalRaciCell, ...],
    ) -> OperationalRaciRow:
        """A manual save replaces every cell, including the sole A, at the version reviewed."""
        if expected_revision < 0:
            raise RaciRowRejected("invalid_revision")
        assignments = ValidRaciCells.from_cells(cells)
        async with self._repository.edit(
            tenant_id=require_tenant_id(tenant_id), project_id=project_id, target=target
        ) as tx:
            if not await tx.may_edit(user_id):
                raise RaciRowRejected("edit_forbidden")
            target_revision_id = await tx.current_target_revision()
            if target_revision_id is None:
                raise RaciRowRejected("target_not_current")
            if target_revision_id != expected_target_revision_id:
                raise RaciRowRejected("target_revision_conflict")
            old = await tx.read()
            revision = 0 if old is None else old.revision
            if revision != expected_revision:
                raise RaciRowRejected("revision_conflict")
            role_ids = assignments.role_ids
            if await tx.registered_role_ids(role_ids) != role_ids:
                raise RaciRowRejected("role_not_registered")
            row = OperationalRaciRow(
                target=target,
                target_revision_id=target_revision_id,
                revision=revision + 1,
                assignments=assignments,
                verified_by=user_id,
                verified_at=datetime.now(UTC),
            )
            await tx.write(row)
        return row
