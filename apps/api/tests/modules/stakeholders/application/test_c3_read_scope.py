"""TS-JV1-C3-READ-SCOPE-001: matrix read scope uses live, explicit organizational facts."""

from uuid import UUID, uuid4

import pytest

from src.stakeholders.application.c3_read_scope import (
    C3ReadPrincipal,
    ProjectDirectorAssignment,
    ProjectManagerAssignment,
    c3_read_scope,
)


@pytest.mark.parametrize("as_admin", [True, False])
def test_admin_and_assigned_director_can_read_all_projects_in_active_organization(
    as_admin: bool,
) -> None:
    tenant, outsider, actor, first, second = (uuid4() for _ in range(5))
    principal = C3ReadPrincipal(tenant, actor, "admin" if as_admin else "user", True)
    directors = () if as_admin else (ProjectDirectorAssignment(tenant, actor),)
    result = c3_read_scope(principal, directors=directors)
    assert result.organization_wide
    assert result.allows(tenant, first)
    assert result.allows(tenant, second)
    assert not result.allows(outsider, first)


def test_project_manager_reads_each_explicit_project_and_no_other() -> None:
    tenant, outsider, actor, colleague, first, second, unrelated = (uuid4() for _ in range(7))
    result = c3_read_scope(
        C3ReadPrincipal(tenant, actor, "user", True),
        project_managers=(
            ProjectManagerAssignment(tenant, first, actor),
            ProjectManagerAssignment(tenant, second, actor),
            ProjectManagerAssignment(tenant, unrelated, colleague),
            ProjectManagerAssignment(outsider, unrelated, actor),
        ),
        directors=(ProjectDirectorAssignment(outsider, actor),),
    )
    assert not result.organization_wide
    assert result.project_ids == frozenset({first, second})
    assert result.allows(tenant, first)
    assert result.allows(tenant, second)
    assert not result.allows(tenant, unrelated)
    assert not result.allows(outsider, first)


@pytest.mark.parametrize("role", ["user", "viewer"])
def test_generic_org_role_and_someone_elses_assignment_are_not_enough(role: str) -> None:
    tenant, actor, other, project = (uuid4() for _ in range(4))
    result = c3_read_scope(
        C3ReadPrincipal(tenant, actor, role, True),
        directors=(ProjectDirectorAssignment(tenant, other),),
        project_managers=(ProjectManagerAssignment(tenant, project, other),),
    )
    assert not result.allows(tenant, project)


@pytest.mark.parametrize(("role", "active"), [("admin", False), ("api", True), ("unknown", True)])
def test_nonhuman_inactive_or_unknown_principal_gets_no_scope(role: str, active: bool) -> None:
    tenant, actor, project = (uuid4() for _ in range(3))
    result = c3_read_scope(
        C3ReadPrincipal(tenant, actor, role, active),
        directors=(ProjectDirectorAssignment(tenant, actor),),
        project_managers=(ProjectManagerAssignment(tenant, project, actor),),
    )
    assert not result.organization_wide
    assert result.project_ids == frozenset[UUID]()
    assert not result.allows(tenant, project)
