"""TS-JV1-C3-PROJECT-ACCESS-001: scoped matrix review and human role acceptance."""

from uuid import uuid4

import pytest

from src.stakeholders.application.c3_project_access import (
    C3Principal,
    ProjectDirectorAssignment,
    ProjectManagerAssignment,
    c3_read_scope,
    c3_write_allowed,
)


@pytest.mark.parametrize("as_admin", [True, False])
def test_admin_and_assigned_director_can_read_all_projects_in_active_organization(
    as_admin: bool,
) -> None:
    tenant, outsider, actor, first, second = (uuid4() for _ in range(5))
    principal = C3Principal(tenant, actor, "admin" if as_admin else "user", True)
    directors = () if as_admin else (ProjectDirectorAssignment(tenant, actor),)
    result = c3_read_scope(principal, directors=directors)
    assert result.organization_wide
    assert result.allows(tenant, first)
    assert result.allows(tenant, second)
    assert not result.allows(outsider, first)


def test_project_manager_reads_each_explicit_project_and_no_other() -> None:
    tenant, outsider, actor, colleague, first, second, unrelated = (uuid4() for _ in range(7))
    result = c3_read_scope(
        C3Principal(tenant, actor, "user", True),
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
        C3Principal(tenant, actor, role, True),
        directors=(ProjectDirectorAssignment(tenant, other),),
        project_managers=(ProjectManagerAssignment(tenant, project, other),),
    )
    assert not result.allows(tenant, project)


@pytest.mark.parametrize(("role", "active"), [("admin", False), ("api", True), ("unknown", True)])
def test_nonhuman_inactive_or_unknown_principal_gets_no_scope(role: str, active: bool) -> None:
    tenant, actor, project = (uuid4() for _ in range(3))
    result = c3_read_scope(
        C3Principal(tenant, actor, role, active),
        directors=(ProjectDirectorAssignment(tenant, actor),),
        project_managers=(ProjectManagerAssignment(tenant, project, actor),),
    )
    assert not result.organization_wide
    assert not result.allows(tenant, project)


@pytest.mark.parametrize("profile", ["admin", "pm", "director"])
def test_matrix_edit_and_role_acceptance_follow_actual_actor_scope(profile: str) -> None:
    tenant, other_tenant, actor, outside_actor, first, second = (uuid4() for _ in range(6))
    principal = C3Principal(tenant, actor, "admin" if profile == "admin" else "user", True)
    assignments = (
        ProjectManagerAssignment(tenant, first, actor if profile == "pm" else outside_actor),
        ProjectManagerAssignment(tenant, second, outside_actor),
        ProjectManagerAssignment(other_tenant, second, actor),
    )
    directors = (ProjectDirectorAssignment(tenant, actor),) if profile == "director" else ()
    assert c3_read_scope(principal, directors=directors, project_managers=assignments).allows(
        tenant, first
    )
    assert c3_write_allowed(principal, tenant, first, project_managers=assignments) == (
        profile in {"admin", "pm"}
    )
    assert c3_write_allowed(principal, tenant, second, project_managers=assignments) == (
        profile == "admin"
    )
    assert not c3_write_allowed(principal, other_tenant, second, project_managers=assignments)


@pytest.mark.parametrize(
    ("role", "active"), [("viewer", True), ("api", True), ("admin", False), ("user", False)]
)
def test_product_readonly_inactive_or_api_accounts_cannot_write(role: str, active: bool) -> None:
    tenant, actor, project = (uuid4() for _ in range(3))
    assignment = ProjectManagerAssignment(tenant, project, actor)
    assert not c3_write_allowed(
        C3Principal(tenant, actor, role, active), tenant, project, project_managers=(assignment,)
    )


def test_generic_user_cannot_write_without_current_pm_assignment() -> None:
    tenant, actor, project = (uuid4() for _ in range(3))
    assert not c3_write_allowed(C3Principal(tenant, actor, "user", True), tenant, project)
