"""TS-JV1-RACI-KEY-OBLIGATION-001: mark a revision-bound obligation in an explicit command."""

from __future__ import annotations

from uuid import UUID

from src.core.tenants.types import require_tenant_id
from src.stakeholders.domain.key_raci_obligation import KeyRaciObligation, KeyRaciObligationError
from src.stakeholders.ports.key_raci_obligation_repository import KeyRaciObligationRepository


class MarkKeyRaciObligation:
    def __init__(self, repository: KeyRaciObligationRepository) -> None:
        self._repository = repository

    async def execute(
        self,
        *,
        tenant_id: UUID,
        project_id: UUID,
        obligation_id: UUID,
        expected_source_revision_id: UUID,
        expected_clause_id: UUID,
        actor_id: UUID,
    ) -> KeyRaciObligation:
        async with self._repository.edit(
            tenant_id=require_tenant_id(tenant_id),
            project_id=project_id,
            obligation_id=obligation_id,
        ) as locked:
            if not await locked.may_edit(actor_id):
                raise KeyRaciObligationError("edit_forbidden")
            source = await locked.current_approved_source()
            if source is None:
                raise KeyRaciObligationError("approved_source_unavailable")
            if (
                source.obligation_id != obligation_id
                or source.revision_id != expected_source_revision_id
                or source.clause_id != expected_clause_id
            ):
                raise KeyRaciObligationError("source_changed")
            previous = await locked.read_designation(source)
            if previous is not None:
                if previous.source != source:
                    raise KeyRaciObligationError("designation_mismatch")
                return previous
            designation = KeyRaciObligation(source=source, marked_by=actor_id)
            await locked.insert_designation(designation)
            return designation
