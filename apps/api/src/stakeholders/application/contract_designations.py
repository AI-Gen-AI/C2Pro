"""TS-JV1-ROLE-DESIGNATIONS-001: present known contract designations with safe evidence."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from src.stakeholders.application.role_contract_evidence import (
    ContractRoleLocator,
    RoleContractSource,
)
from src.stakeholders.domain.contract_designations import (
    ContractDesignationKind,
    ContractRoleKey,
    recognize_contract_designation,
)


@dataclass(frozen=True, slots=True)
class ContractDesignationCandidate:
    kind: ContractDesignationKind
    role_key: ContractRoleKey
    label: str
    locator: ContractRoleLocator

    @property
    def origin(self) -> str:
        return "designado por contrato"


class ReadContractDesignations:
    """Recognize only explicit designations from the approved, anonymized source.

    Nothing is persisted, no coverage is asserted, and no person is assigned to a role.
    """

    def __init__(self, source: RoleContractSource) -> None:
        self._source = source

    async def execute(
        self, *, tenant_id: UUID, project_id: UUID
    ) -> tuple[ContractDesignationCandidate, ...]:
        results: list[ContractDesignationCandidate] = []
        for excerpt in await self._source.load(tenant_id=tenant_id, project_id=project_id):
            if designation := recognize_contract_designation(excerpt.sanitized_text):
                results.append(
                    ContractDesignationCandidate(
                        kind=designation.kind,
                        role_key=designation.role_key,
                        label=designation.label,
                        locator=excerpt.locator,
                    )
                )
        return tuple(results)
