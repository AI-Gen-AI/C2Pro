"""TS-JV1-RACI-ROW-001: ADR-037 D6 operational row and atomic replacement input."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Self
from uuid import UUID

from src.shared_kernel.enums import RACIRole


class RaciTargetKind(StrEnum):
    WBS_PACKAGE = "wbs_package"
    CONTRACT_OBLIGATION = "contract_obligation"


class RaciRowRejected(ValueError):
    """A stable rejection code; no scope or evidence data is exposed."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


@dataclass(frozen=True, slots=True, kw_only=True)
class OperationalRaciTarget:
    kind: RaciTargetKind
    id: UUID


@dataclass(frozen=True, slots=True, kw_only=True)
class OperationalRaciCell:
    role_id: UUID
    category: RACIRole


@dataclass(frozen=True, slots=True)
class ValidRaciCells:
    """The whole row is the write unit: one cell per registered role and exactly one A."""

    cells: tuple[OperationalRaciCell, ...]

    def __post_init__(self) -> None:
        accountable_count = sum(cell.category == RACIRole.ACCOUNTABLE for cell in self.cells)
        if accountable_count == 0:
            raise RaciRowRejected("accountable_required")
        if accountable_count > 1:
            raise RaciRowRejected("multiple_accountables")
        if len(self.role_ids) != len(self.cells):
            raise RaciRowRejected("duplicate_role")

    @property
    def role_ids(self) -> frozenset[UUID]:
        return frozenset(cell.role_id for cell in self.cells)

    @property
    def accountable_role_id(self) -> UUID:
        return next(cell.role_id for cell in self.cells if cell.category == RACIRole.ACCOUNTABLE)

    @classmethod
    def from_cells(cls, cells: tuple[OperationalRaciCell, ...]) -> Self:
        # The matrix order is a presentation concern, not a hidden business change.
        return cls(tuple(sorted(cells, key=lambda cell: cell.role_id)))


@dataclass(frozen=True, slots=True, kw_only=True)
class OperationalRaciRow:
    target: OperationalRaciTarget
    target_revision_id: UUID
    revision: int
    assignments: ValidRaciCells
    verified_by: UUID
    verified_at: datetime

    @property
    def cells(self) -> tuple[OperationalRaciCell, ...]:
        return self.assignments.cells

    @property
    def accountable_role_id(self) -> UUID:
        return self.assignments.accountable_role_id
