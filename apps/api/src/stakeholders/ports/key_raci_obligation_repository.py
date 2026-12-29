"""TS-JV1-RACI-KEY-OBLIGATION-001: locked, scoped context for marking a key obligation."""

from __future__ import annotations

from contextlib import AbstractAsyncContextManager
from typing import Protocol
from uuid import UUID

from src.core.tenants.types import TenantId
from src.stakeholders.domain.key_raci_obligation import KeyRaciObligation, RaciObligationSource


class LockedKeyRaciObligation(Protocol):
    async def may_edit(self, actor_id: UUID) -> bool:
        """Resolve the authenticated human's current edit scope for this project."""
        ...

    async def current_approved_source(self) -> RaciObligationSource | None:
        """Resolve an active canonical obligation with an exact clause on a current approved revision.

        Check the obligation, document, revision and clause in tenant/project scope. Do not
        infer from clause categories, milestones, historical approvals or legacy fallbacks.
        """
        ...

    async def read_designation(self, source: RaciObligationSource) -> KeyRaciObligation | None:
        """Read only a mark for the obligation and exact source; never look at other revisions."""
        ...

    async def insert_designation(self, designation: KeyRaciObligation) -> None:
        """Stage a mark only. Do not create or change a RACI row, a clause or an approval."""
        ...


class KeyRaciObligationRepository(Protocol):
    def edit(
        self, *, tenant_id: TenantId, project_id: UUID, obligation_id: UUID
    ) -> AbstractAsyncContextManager[LockedKeyRaciObligation]:
        """Check scope and serialize concurrent source changes and edits through transaction commit."""
        ...
