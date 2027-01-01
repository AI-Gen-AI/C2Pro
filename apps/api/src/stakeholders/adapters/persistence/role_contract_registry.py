"""Transactional, project-scoped D5 consent. No provider, cache or text fallback."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from src.stakeholders.adapters.persistence.role_contract_inventory import (
    ClosedContractInventory,
    load_locked_closed_inventory,
)
from src.stakeholders.adapters.persistence.role_contract_provenance import (
    MAX_CLAUSES,
    MAX_SOURCE_CHARS,
    RoleContractProvenanceUnavailable,
)
from src.stakeholders.application.role_contract_evidence import ContractRoleEvidence


class ActivationReason(StrEnum):
    APPROVED_CONTRACT_REVIEW = "approved_contract_review"


class RevocationReason(StrEnum):
    SOURCE_CHANGED = "source_changed"
    PERMISSION_WITHDRAWN = "permission_withdrawn"
    OTHER_POLICY = "other_policy"


class RoleContractPermissionRequired(ValueError):
    """Untitled scope or actor; no details of a foreign project are returned."""


@dataclass(frozen=True, slots=True)
class ContractRevisionSelection:
    document_id: UUID
    revision_id: UUID
    clause_ids: tuple[UUID, ...]


def _manifest(item: ClosedContractInventory) -> dict[str, Any]:
    binding = item.binding
    return {
        "document_id": str(binding.document_id),
        "revision_id": str(binding.revision_id),
        "blob_sha256": binding.blob_sha256,
        "artifact_id": str(binding.artifact_id),
        "artifact_version": binding.artifact_version,
        "artifact_sha256": binding.artifact_sha256,
        "clauses": [[str(c.clause_id), c.text_sha256] for c in binding.clauses],
        "pages": [[str(p.clause_id), p.page] for p in item.pages],
        "roles": [[str(r.location.clause_id), r.label.value] for r in item.recognized],
    }


class RoleContractRegistry:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _authorize(self, scope: dict[str, UUID], *, write: bool) -> None:
        if not self._session.in_transaction():
            raise RoleContractPermissionRequired("contract_project_authority_required")
        ctx = await self._session.scalar(text("SELECT current_setting('app.current_tenant', true)"))
        if ctx != str(scope["tenant"]):
            raise RoleContractPermissionRequired("contract_project_authority_required")
        # Project row serializes both orders of grant consumption/revocation,
        # even when there is no active activation. Membership and the user's
        # active tenant/id are checked live and locked through the transaction.
        project_lock = "NO KEY UPDATE" if write else "SHARE"
        if (
            await self._session.scalar(
                text(f"""
            SELECT p.id FROM public.projects p
            WHERE p.id = :project AND p.tenant_id = :tenant
              AND EXISTS (SELECT 1 FROM public.project_role_contract_administrators a
                          WHERE a.tenant_id = p.tenant_id AND a.project_id = p.id AND a.user_id = :actor)
            FOR {project_lock} OF p NOWAIT
        """),
                scope,
            )
            is None
        ):
            raise RoleContractPermissionRequired("contract_project_authority_required")
        if (
            await self._session.scalar(
                text("""
            SELECT a.user_id FROM public.project_role_contract_administrators a
            JOIN public.users u ON u.id = a.user_id AND u.tenant_id = a.tenant_id
            WHERE a.tenant_id = :tenant AND a.project_id = :project AND a.user_id = :actor
              AND u.is_active AND u.role::text IN ('admin', 'user')
            FOR SHARE OF u, a NOWAIT
        """),
                scope,
            )
            is None
        ):
            raise RoleContractPermissionRequired("contract_project_authority_required")

    async def _load_inventory(
        self,
        scope: dict[str, UUID],
        selected: Sequence[ContractRevisionSelection],
    ) -> tuple[ClosedContractInventory, ...]:
        if (
            not selected
            or len(selected) > MAX_CLAUSES
            or any(
                not row.clause_ids or len(set(row.clause_ids)) != len(row.clause_ids)
                for row in selected
            )
            or sum(len(row.clause_ids) for row in selected) > MAX_CLAUSES
            or len({row.document_id for row in selected}) != len(selected)
        ):
            raise RoleContractProvenanceUnavailable("contract_inventory_unavailable")
        inventories: list[ClosedContractInventory] = []
        source_chars = 0
        for row in sorted(selected, key=lambda row: row.document_id):
            current = await load_locked_closed_inventory(
                self._session,
                tenant_id=scope["tenant"],
                project_id=scope["project"],
                document_id=row.document_id,
                revision_id=row.revision_id,
            )
            if {clause.clause_id for clause in current.binding.clauses} != set(row.clause_ids):
                raise RoleContractProvenanceUnavailable("contract_inventory_unavailable")
            source_chars += current.source_chars
            if source_chars > MAX_SOURCE_CHARS:
                raise RoleContractProvenanceUnavailable("contract_inventory_unavailable")
            inventories.append(current)
        return tuple(inventories)

    async def activate(
        self,
        *,
        tenant_id: UUID,
        project_id: UUID,
        actor_id: UUID,
        selection: tuple[ContractRevisionSelection, ...],
        reason: ActivationReason,
    ) -> None:
        scope = {"tenant": tenant_id, "project": project_id, "actor": actor_id}
        try:
            await self._authorize(scope, write=True)
            if (
                await self._session.scalar(
                    text("""
                SELECT id FROM public.project_role_contract_activations
                WHERE tenant_id = :tenant AND project_id = :project AND revoked_at IS NULL
            """),
                    scope,
                )
                is not None
            ):
                raise RoleContractProvenanceUnavailable("contract_activation_exists")
            inventory = await self._load_inventory(scope, selection)
            await self._session.execute(
                text("""
                INSERT INTO public.project_role_contract_activations
                    (id, tenant_id, project_id, activated_by, activate_reason, manifest)
                VALUES (:id, :tenant, :project, :actor, :reason, CAST(:manifest AS jsonb))
            """),
                {
                    **scope,
                    "id": uuid4(),
                    "reason": reason.value,
                    "manifest": json.dumps([_manifest(item) for item in inventory]),
                },
            )
        except DBAPIError:
            raise RoleContractProvenanceUnavailable("contract_activation_failed") from None

    async def revoke(
        self,
        *,
        tenant_id: UUID,
        project_id: UUID,
        actor_id: UUID,
        reason: RevocationReason,
    ) -> None:
        scope = {"tenant": tenant_id, "project": project_id, "actor": actor_id}
        try:
            await self._authorize(scope, write=True)
            revoked = await self._session.scalar(
                text("""
                UPDATE public.project_role_contract_activations
                SET revoked_by = :actor, revoked_at = clock_timestamp(), revoke_reason = :reason
                WHERE tenant_id = :tenant AND project_id = :project AND revoked_at IS NULL
                RETURNING id
            """),
                {**scope, "reason": reason.value},
            )
            if revoked is None:
                raise RoleContractProvenanceUnavailable("contract_activation_unavailable")
        except DBAPIError:
            raise RoleContractProvenanceUnavailable("contract_revocation_failed") from None

    async def load(
        self,
        *,
        tenant_id: UUID,
        project_id: UUID,
        actor_id: UUID,
    ) -> tuple[ContractRoleEvidence, ...]:
        """Call and consume in one transaction. Do not enqueue, cache or reuse its result."""
        scope = {"tenant": tenant_id, "project": project_id, "actor": actor_id}
        try:
            await self._authorize(scope, write=False)
            active = await self._session.scalar(
                text("""
                SELECT manifest FROM public.project_role_contract_activations
                WHERE tenant_id = :tenant AND project_id = :project AND revoked_at IS NULL
                FOR SHARE NOWAIT
            """),
                scope,
            )
            if not isinstance(active, list):
                raise RoleContractProvenanceUnavailable("contract_activation_unavailable")
            try:
                selected = tuple(
                    ContractRevisionSelection(
                        UUID(row["document_id"]),
                        UUID(row["revision_id"]),
                        tuple(UUID(clause_id) for clause_id, _ in row["clauses"]),
                    )
                    for row in active
                )
            except (ValueError, TypeError, KeyError, AttributeError):
                raise RoleContractProvenanceUnavailable("contract_inventory_unavailable") from None
            inventory = await self._load_inventory(scope, selected)
            if [_manifest(item) for item in inventory] != active:
                raise RoleContractProvenanceUnavailable("contract_inventory_unavailable")
            return tuple(evidence for item in inventory for evidence in item.recognized)
        except DBAPIError:
            raise RoleContractProvenanceUnavailable("contract_source_check_failed") from None
