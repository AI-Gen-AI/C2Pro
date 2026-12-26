"""TS-JV1-C3-RACI-PROJECTION: build a read model from one authorized project receipt."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID

from src.stakeholders.domain.operational_raci_row import (
    OperationalRaciCell,
    OperationalRaciRow,
    RaciTargetKind,
)


@dataclass(frozen=True, slots=True)
class ContractRegistration:
    """Display locator only. Not contract text, a quotation, or a person."""

    clause: str
    page: int


@dataclass(frozen=True, slots=True)
class ExplicitRoleAdmission:
    """Marker for a role admitted by a human, never a pending suggestion."""


@dataclass(frozen=True, slots=True)
class RegisteredRole:
    id: UUID
    name: str
    origin: ContractRegistration | ExplicitRoleAdmission


@dataclass(frozen=True, slots=True)
class ApprovedWorkPackage:
    id: UUID
    code: str
    name: str


@dataclass(frozen=True, slots=True)
class ApprovedWorkPackages:
    baseline_id: UUID
    packages: tuple[ApprovedWorkPackage, ...]


class RaciRowState(StrEnum):
    UNASSIGNED = "unassigned"
    SAVED = "saved"
    NEEDS_REVIEW = "needs_review"


@dataclass(frozen=True, slots=True)
class PackageRaciProjection:
    package: ApprovedWorkPackage
    revision: int
    state: RaciRowState
    assignments: tuple[OperationalRaciCell, ...] = ()


@dataclass(frozen=True, slots=True)
class OperationalRaciProjection:
    baseline_id: UUID | None
    registered_roles: tuple[RegisteredRole, ...]
    rows: tuple[PackageRaciProjection, ...]


class RaciProjectionConflict(ValueError):
    """An inconsistent receipt cannot be displayed as a valid matrix."""


def project_operational_raci(
    *,
    approved: ApprovedWorkPackages | None,
    registered_roles: tuple[RegisteredRole, ...],
    recorded_rows: tuple[OperationalRaciRow, ...],
) -> OperationalRaciProjection:
    """Project the WBS slice without live WBS, legacy tasks or unadmitted proposals.

    The caller authorizes and reads a consistent receipt scoped to one tenant and
    project. This assembler does not authorize, infer a baseline, or persist changes.
    No WBS approved leaves the role register readable, but has no package matrix.
    """
    role_ids = frozenset(role.id for role in registered_roles)
    if len(role_ids) != len(registered_roles):
        raise RaciProjectionConflict("duplicate_role")
    if approved is None:
        return OperationalRaciProjection(None, registered_roles, ())

    package_ids = frozenset(package.id for package in approved.packages)
    if len(package_ids) != len(approved.packages):
        raise RaciProjectionConflict("duplicate_package")
    current: dict[UUID, OperationalRaciRow] = {}
    for row in recorded_rows:
        if (
            row.target.kind != RaciTargetKind.WBS_PACKAGE
            or row.target_revision_id != approved.baseline_id
            or row.target.id not in package_ids
        ):
            continue
        if row.target.id in current:
            raise RaciProjectionConflict("duplicate_row")
        current[row.target.id] = row

    rows = []
    for package in approved.packages:
        assignment = current.get(package.id)
        if assignment is None:
            rows.append(PackageRaciProjection(package, 0, RaciRowState.UNASSIGNED))
        elif not assignment.assignments.role_ids.issubset(role_ids):
            # Do not silently remove a role or report a partial row as valid.
            rows.append(
                PackageRaciProjection(package, assignment.revision, RaciRowState.NEEDS_REVIEW)
            )
        else:
            rows.append(
                PackageRaciProjection(
                    package, assignment.revision, RaciRowState.SAVED, assignment.cells
                )
            )
    return OperationalRaciProjection(approved.baseline_id, registered_roles, tuple(rows))
