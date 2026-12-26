"""TS-JV1-ROLE-SOURCE-001: scoped, redacted D5 input contract (ADR-037)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol
from uuid import UUID


@dataclass(frozen=True, slots=True)
class ContractRoleLocator:
    document_id: UUID
    revision_id: UUID
    clause_id: UUID
    clause: str | None


@dataclass(frozen=True, slots=True)
class ContractRoleExcerpt:
    locator: ContractRoleLocator
    sanitized_text: str = field(repr=False)


class ContractRoleSourceUnavailable(RuntimeError):
    """No authorized, bounded and anonymized contract input can be supplied."""


class RoleContractSource(Protocol):
    async def load(self, *, tenant_id: UUID, project_id: UUID) -> tuple[ContractRoleExcerpt, ...]:
        """Read contract evidence from the project's current explicitly approved revisions."""
        ...
