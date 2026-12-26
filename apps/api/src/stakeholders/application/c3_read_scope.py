"""TS-JV1-C3-READ-SCOPE-001: C3 matrix read scope, not a product authorization adapter."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True, slots=True)
class C3ReadPrincipal:
    tenant_id: UUID
    user_id: UUID
    role: str
    active: bool


@dataclass(frozen=True, slots=True)
class ProjectDirectorAssignment:
    tenant_id: UUID
    user_id: UUID


@dataclass(frozen=True, slots=True)
class ProjectManagerAssignment:
    tenant_id: UUID
    project_id: UUID
    user_id: UUID


@dataclass(frozen=True, slots=True)
class C3ReadScope:
    tenant_id: UUID
    organization_wide: bool = False
    project_ids: frozenset[UUID] = frozenset()

    def allows(self, tenant_id: UUID, project_id: UUID) -> bool:
        return tenant_id == self.tenant_id and (
            self.organization_wide or project_id in self.project_ids
        )


def c3_read_scope(
    principal: C3ReadPrincipal,
    *,
    directors: tuple[ProjectDirectorAssignment, ...] = (),
    project_managers: tuple[ProjectManagerAssignment, ...] = (),
) -> C3ReadScope:
    """Limit C3 matrix reads to authorized projects in the active organization.

    The future adapter must supply only current, trusted server-side membership
    and assignment facts. Never derive PM/director from a title, project creation,
    an extracted stakeholder, review grants, or values sent by a client.
    This result cannot authorize writes or contractual evidence access.
    """
    tenant = principal.tenant_id
    actor = principal.user_id
    if not principal.active or principal.role not in {"admin", "user", "viewer"}:
        return C3ReadScope(tenant)
    if principal.role == "admin" or any(
        (assignment.tenant_id, assignment.user_id) == (tenant, actor) for assignment in directors
    ):
        return C3ReadScope(tenant, organization_wide=True)
    return C3ReadScope(
        tenant_id=tenant,
        project_ids=frozenset(
            assignment.project_id
            for assignment in project_managers
            if (assignment.tenant_id, assignment.user_id) == (tenant, actor)
        ),
    )
