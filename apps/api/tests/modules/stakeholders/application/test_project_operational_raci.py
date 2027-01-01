"""TS-JV1-C3-RACI-PROJECTION: approved snapshot and explicit role registration only."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest

from src.shared_kernel.enums import RACIRole
from src.stakeholders.application.project_operational_raci import (
    ApprovedWorkPackage,
    ApprovedWorkPackages,
    ContractRegistration,
    ExplicitRoleAdmission,
    RaciProjectionConflict,
    RaciRowState,
    RegisteredRole,
    project_operational_raci,
)
from src.stakeholders.domain.operational_raci_row import (
    OperationalRaciCell,
    OperationalRaciRow,
    OperationalRaciTarget,
    RaciTargetKind,
    ValidRaciCells,
)


@pytest.fixture
def scope() -> tuple[ApprovedWorkPackages, RegisteredRole, RegisteredRole]:
    pkg, second = (
        ApprovedWorkPackage(uuid4(), "1.2", "Montaje"),
        ApprovedWorkPackage(uuid4(), "1.3", "Pruebas"),
    )
    approved = ApprovedWorkPackages(uuid4(), (pkg, second))
    role = RegisteredRole(uuid4(), "Dirección de obra", ContractRegistration("4.2", 12))
    admitted = RegisteredRole(uuid4(), "Control de calidad", ExplicitRoleAdmission())
    return approved, role, admitted


def recorded(
    target_id: UUID,
    baseline_id: UUID,
    role_id: UUID,
    *,
    target_kind: RaciTargetKind = RaciTargetKind.WBS_PACKAGE,
) -> OperationalRaciRow:
    return OperationalRaciRow(
        target=OperationalRaciTarget(kind=target_kind, id=target_id),
        target_revision_id=baseline_id,
        revision=2,
        assignments=ValidRaciCells(
            (OperationalRaciCell(role_id=role_id, category=RACIRole.ACCOUNTABLE),)
        ),
        verified_by=uuid4(),
        verified_at=datetime.now(UTC),
    )


def test_an_unapproved_wbs_is_not_an_empty_approved_matrix(
    scope: tuple[ApprovedWorkPackages, RegisteredRole, RegisteredRole],
) -> None:
    approved, role, _ = scope
    row = recorded(approved.packages[0].id, approved.baseline_id, role.id)
    result = project_operational_raci(approved=None, registered_roles=(role,), recorded_rows=(row,))
    assert result.baseline_id is None
    assert result.registered_roles == (role,)
    assert result.rows == ()
    empty = project_operational_raci(
        approved=ApprovedWorkPackages(approved.baseline_id, ()),
        registered_roles=(role,),
        recorded_rows=(),
    )
    assert empty.baseline_id == approved.baseline_id
    assert empty.rows == ()


def test_joins_only_exact_current_package_targets_and_never_carries_old_responsibilities(
    scope: tuple[ApprovedWorkPackages, RegisteredRole, RegisteredRole],
) -> None:
    approved, role, admitted = scope
    first, second = approved.packages
    current = recorded(first.id, approved.baseline_id, admitted.id)
    old = recorded(second.id, uuid4(), role.id)
    obligation = recorded(
        second.id, approved.baseline_id, role.id, target_kind=RaciTargetKind.CONTRACT_OBLIGATION
    )
    retired = recorded(uuid4(), approved.baseline_id, admitted.id)
    result = project_operational_raci(
        approved=approved,
        registered_roles=(role, admitted),
        recorded_rows=(current, old, obligation, retired),
    )
    assert result.baseline_id == approved.baseline_id
    assert result.registered_roles == (role, admitted)
    assert [row.package for row in result.rows] == [first, second]
    assert [row.state for row in result.rows] == [RaciRowState.SAVED, RaciRowState.UNASSIGNED]
    assert result.rows[0].revision == current.revision
    assert result.rows[0].assignments == current.cells
    assert result.rows[1].revision == 0
    assert result.rows[1].assignments == ()


def test_a_row_with_a_role_no_longer_registered_is_not_presented_as_current(
    scope: tuple[ApprovedWorkPackages, RegisteredRole, RegisteredRole],
) -> None:
    approved, role, admitted = scope
    row = recorded(approved.packages[0].id, approved.baseline_id, admitted.id)
    result = project_operational_raci(
        approved=approved, registered_roles=(role,), recorded_rows=(row,)
    )
    assert result.rows[0].state is RaciRowState.NEEDS_REVIEW
    assert result.rows[0].revision == row.revision
    assert result.rows[0].assignments == ()


@pytest.mark.parametrize("duplicated", ["role", "package", "row"])
def test_rejects_ambiguous_projection_receipts(
    scope: tuple[ApprovedWorkPackages, RegisteredRole, RegisteredRole], duplicated: str
) -> None:
    approved, role, _ = scope
    row = recorded(approved.packages[0].id, approved.baseline_id, role.id)
    roles = (role, role) if duplicated == "role" else (role,)
    rows = (row, row) if duplicated == "row" else (row,)
    if duplicated == "package":
        approved = ApprovedWorkPackages(approved.baseline_id, approved.packages * 2)
    with pytest.raises(RaciProjectionConflict, match=f"duplicate_{duplicated}"):
        project_operational_raci(approved=approved, registered_roles=roles, recorded_rows=rows)
