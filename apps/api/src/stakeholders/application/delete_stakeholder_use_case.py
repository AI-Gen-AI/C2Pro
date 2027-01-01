"""
Use case for deleting a stakeholder.
"""
from __future__ import annotations

from uuid import UUID

from src.core.tenants.types import require_tenant_id
from src.stakeholders.ports.stakeholder_repository import IStakeholderRepository


class DeleteStakeholderUseCase:
    def __init__(self, repository: IStakeholderRepository):
        self.repository = repository

    async def execute(self, stakeholder_id: UUID, tenant_id: UUID) -> None:
        scoped_tenant_id = require_tenant_id(tenant_id)
        # Borrar algo que no existe (o que es de otro tenant) no es un 204: es
        # un 404, igual que leerlo o editarlo.
        if await self.repository.get_by_id(stakeholder_id, tenant_id=scoped_tenant_id) is None:
            raise ValueError("stakeholder_not_found")
        await self.repository.delete(stakeholder_id, tenant_id=scoped_tenant_id)
        await self.repository.commit()
