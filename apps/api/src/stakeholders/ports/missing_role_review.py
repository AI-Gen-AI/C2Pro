"""TS-JV1-ROLE-REVIEW-001: bounded model and persistence boundaries for role review."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Protocol
from uuid import UUID

from src.core.tenants.types import TenantId
from src.stakeholders.domain.missing_role import (
    MissingRoleCode,
    MissingRoleModelChoice,
    ProjectRoleProfile,
    RoleCoverage,
    role_label,
    role_rationale,
)

if TYPE_CHECKING:
    from src.stakeholders.application.role_contract_evidence import ContractRoleLocator


@dataclass(frozen=True, slots=True)
class ModelRoleExcerpt:
    reference: int
    text: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class PendingRoleProposal:
    id: UUID
    code: MissingRoleCode
    locator: ContractRoleLocator

    @property
    def origin_label(self) -> str:
        return "propuesto por C2Pro"

    @property
    def label(self) -> str:
        return role_label(self.code)

    @property
    def rationale(self) -> str:
        return role_rationale(self.code)


@dataclass(frozen=True, slots=True)
class AcceptedRoleProposal:
    proposal: PendingRoleProposal
    role_id: UUID
    accepted_by: UUID
    accepted_at: datetime


class MissingRoleProvider(Protocol):
    async def propose(
        self,
        *,
        profile: ProjectRoleProfile,
        allowed_codes: frozenset[MissingRoleCode],
        excerpts: tuple[ModelRoleExcerpt, ...],
    ) -> tuple[MissingRoleModelChoice, ...]:
        """Choose optional eligible roles. No repository, tenant data, raw text or free-form labels."""
        ...


class RoleProposalRepository(Protocol):
    async def may_edit(self, *, tenant_id: TenantId, project_id: UUID, user_id: UUID) -> bool: ...

    async def read_coverage(self, *, tenant_id: TenantId, project_id: UUID) -> RoleCoverage | None:
        """Return coverage only when all current approved contract revisions have been reviewed."""
        ...

    async def save_pending(
        self,
        *,
        tenant_id: TenantId,
        project_id: UUID,
        user_id: UUID,
        reviewed_revisions: frozenset[UUID],
        drafts: tuple[PendingRoleProposal, ...],
    ) -> tuple[PendingRoleProposal, ...]:
        """Recheck permission, missing roles and the same approved revision set before saving review drafts.

        Drafts remain outside the registry, with no model text, names, quotes or person assignments.
        """
        ...

    async def accept_pending(
        self,
        *,
        tenant_id: TenantId,
        project_id: UUID,
        user_id: UUID,
        proposal_id: UUID,
    ) -> AcceptedRoleProposal:
        """Under one transaction, verify the actor, same current approved revisions and missing role.

        Bind the acceptance to the exact stored proposal ID in this project and tenant. Insert the
        proposed-origin registry entry and actor/time together; repeated acceptance is idempotent.
        A preview is never this action. Reject if any source or permission changed.
        """
        ...
