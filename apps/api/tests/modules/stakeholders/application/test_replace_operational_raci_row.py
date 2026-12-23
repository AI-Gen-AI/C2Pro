"""TS-JV1-RACI-ROW-001: one-A rules and guarded replacement of a Phase 2 row."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID, uuid4

import pytest

from src.shared_kernel.enums import RACIRole
from src.stakeholders.application.replace_operational_raci_row import ReplaceOperationalRaciRow
from src.stakeholders.domain.operational_raci_row import (
    OperationalRaciCell,
    OperationalRaciRow,
    OperationalRaciTarget,
    RaciRowRejected,
    RaciTargetKind,
)


class MemoryRowTransaction:
    """Staged writes and a target lock, used to exercise the app contract without a database."""

    def __init__(self) -> None:
        self.tenant_id, self.project_id, self.actor = uuid4(), uuid4(), uuid4()
        self.a, self.r, self.c = uuid4(), uuid4(), uuid4()
        self.authorized = True
        self.target_revision_id: UUID | None = uuid4()
        self.reviewed_target_revision_id = self.target_revision_id
        self.existing: OperationalRaciRow | None = None
        self.pending: OperationalRaciRow | None = None
        self.writes: list[OperationalRaciRow] = []
        self.lookups: list[frozenset[UUID]] = []
        self.fail_write = False
        self.lock = asyncio.Lock()

    @asynccontextmanager
    async def edit(
        self, *, tenant_id: UUID, project_id: UUID, target: OperationalRaciTarget
    ) -> AsyncIterator[MemoryRowTransaction]:
        if (tenant_id, project_id) != (self.tenant_id, self.project_id):
            raise RaciRowRejected("target_not_current")
        async with self.lock:
            try:
                yield self
                if self.pending is not None:
                    self.existing = self.pending
                    self.writes.append(self.pending)
            finally:
                self.pending = None

    async def may_edit(self, user_id: UUID) -> bool:
        return self.authorized and user_id == self.actor

    async def current_target_revision(self) -> UUID | None:
        return self.target_revision_id

    async def read(self) -> OperationalRaciRow | None:
        return self.existing

    async def registered_role_ids(self, role_ids: frozenset[UUID]) -> frozenset[UUID]:
        self.lookups.append(role_ids)
        return role_ids & {self.a, self.r, self.c}

    async def write(self, row: OperationalRaciRow) -> None:
        self.pending = row
        if self.fail_write:
            raise RuntimeError("storage failure")


def _assignment(role_id: UUID, category: RACIRole) -> OperationalRaciCell:
    return OperationalRaciCell(role_id=role_id, category=category)


async def _replace(
    transaction: MemoryRowTransaction,
    expected: int,
    target: OperationalRaciTarget,
    *cells: OperationalRaciCell,
) -> OperationalRaciRow:
    return await ReplaceOperationalRaciRow(transaction).execute(
        tenant_id=transaction.tenant_id,
        project_id=transaction.project_id,
        user_id=transaction.actor,
        target=target,
        expected_revision=expected,
        expected_target_revision_id=transaction.reviewed_target_revision_id,
        cells=cells,
    )


@pytest.mark.parametrize("kind", list(RaciTargetKind))
async def test_replaces_an_entire_current_row_and_transfers_a_in_one_write(
    kind: RaciTargetKind,
) -> None:
    db = MemoryRowTransaction()
    target = OperationalRaciTarget(kind=kind, id=uuid4())
    first = await _replace(
        db,
        0,
        target,
        _assignment(db.r, RACIRole.RESPONSIBLE),
        _assignment(db.a, RACIRole.ACCOUNTABLE),
        _assignment(db.c, RACIRole.CONSULTED),
    )
    assert first.revision == 1 and first.target == target and first.verified_by == db.actor
    assert db.existing == first
    assert first.target_revision_id == db.reviewed_target_revision_id
    second = await _replace(
        db, 1, target, _assignment(db.a, RACIRole.INFORMED), _assignment(db.r, RACIRole.ACCOUNTABLE)
    )
    assert second.revision == 2 and db.existing == second
    assert second.accountable_role_id == db.r
    assert db.lookups == [frozenset({db.a, db.r, db.c}), frozenset({db.a, db.r})]
    assert db.writes == [first, second]  # no intermediate zero-A or two-A write
    assert db.c not in {cell.role_id for cell in second.cells}


@pytest.mark.parametrize(
    ("categories", "duplicate", "error"),
    [
        ([], False, "accountable_required"),
        ([RACIRole.RESPONSIBLE], False, "accountable_required"),
        ([RACIRole.ACCOUNTABLE, RACIRole.ACCOUNTABLE], False, "multiple_accountables"),
        ([RACIRole.ACCOUNTABLE, RACIRole.RESPONSIBLE], True, "duplicate_role"),
    ],
)
async def test_invalid_candidate_never_reaches_the_write(
    categories: list[RACIRole],
    duplicate: bool,
    error: str,
) -> None:
    db = MemoryRowTransaction()
    target = OperationalRaciTarget(kind=RaciTargetKind.WBS_PACKAGE, id=uuid4())
    cells = [_assignment(db.a if duplicate else uuid4(), category) for category in categories]
    with pytest.raises(RaciRowRejected, match=error):
        await _replace(db, 0, target, *cells)
    assert db.writes == [] and db.lookups == []


@pytest.mark.parametrize(
    ("condition", "error"),
    [
        ("retired_or_unapproved", "target_not_current"),
        ("source_changed", "target_revision_conflict"),
        ("cannot_edit", "edit_forbidden"),
        ("unaccepted_role", "role_not_registered"),
        ("stale", "revision_conflict"),
    ],
)
async def test_wrong_scope_or_stale_write_fails_closed(condition: str, error: str) -> None:
    db = MemoryRowTransaction()
    target = OperationalRaciTarget(kind=RaciTargetKind.CONTRACT_OBLIGATION, id=uuid4())
    if condition == "retired_or_unapproved":
        db.target_revision_id = None
    if condition == "source_changed":
        db.target_revision_id = uuid4()
    if condition == "cannot_edit":
        db.authorized = False
    with pytest.raises(RaciRowRejected, match=error):
        await _replace(
            db,
            1 if condition == "stale" else 0,
            target,
            _assignment(uuid4() if condition == "unaccepted_role" else db.a, RACIRole.ACCOUNTABLE),
        )
    assert db.existing is None and db.writes == []


async def test_racing_writes_based_on_the_same_version_cannot_both_win() -> None:
    db = MemoryRowTransaction()
    target = OperationalRaciTarget(kind=RaciTargetKind.WBS_PACKAGE, id=uuid4())
    _results = await asyncio.gather(
        _replace(db, 0, target, _assignment(db.a, RACIRole.ACCOUNTABLE)),
        _replace(db, 0, target, _assignment(db.r, RACIRole.ACCOUNTABLE)),
        return_exceptions=True,
    )
    assert sum(isinstance(result, OperationalRaciRow) for result in _results) == 1
    assert [exc.code for exc in _results if isinstance(exc, RaciRowRejected)] == [
        "revision_conflict"
    ]
    assert len(db.writes) == 1


async def test_storage_failure_does_not_leave_a_partially_replaced_row() -> None:
    db = MemoryRowTransaction()
    target = OperationalRaciTarget(kind=RaciTargetKind.WBS_PACKAGE, id=uuid4())
    first = await _replace(db, 0, target, _assignment(db.a, RACIRole.ACCOUNTABLE))
    db.fail_write = True
    with pytest.raises(RuntimeError, match="storage failure"):
        await _replace(db, 1, target, _assignment(db.r, RACIRole.ACCOUNTABLE))
    assert db.existing == first and db.writes == [first]


async def test_negative_revision_is_not_an_operational_command() -> None:
    db = MemoryRowTransaction()
    target = OperationalRaciTarget(kind=RaciTargetKind.WBS_PACKAGE, id=uuid4())
    with pytest.raises(RaciRowRejected, match="invalid_revision"):
        await _replace(db, -1, target, _assignment(db.a, RACIRole.ACCOUNTABLE))
    assert db.writes == [] and db.lookups == []


async def test_foreign_project_cannot_reuse_a_target_or_register_a_row() -> None:
    db = MemoryRowTransaction()
    target = OperationalRaciTarget(kind=RaciTargetKind.WBS_PACKAGE, id=uuid4())
    with pytest.raises(RaciRowRejected, match="target_not_current"):
        await ReplaceOperationalRaciRow(db).execute(
            tenant_id=db.tenant_id,
            project_id=uuid4(),
            user_id=db.actor,
            target=target,
            expected_revision=0,
            expected_target_revision_id=db.reviewed_target_revision_id,
            cells=(_assignment(db.a, RACIRole.ACCOUNTABLE),),
        )
    assert not db.writes
