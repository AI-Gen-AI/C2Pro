"""TS-JV1-RACI-KEY-OBLIGATION-001: explicit, revision-bound designation."""

from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from src.stakeholders.application.mark_key_raci_obligation import MarkKeyRaciObligation
from src.stakeholders.domain.key_raci_obligation import KeyRaciObligationError, RaciObligationSource


class _Fixture:
    def __init__(self) -> None:
        self.tenant, self.project, self.obligation, self.revision, self.actor = (
            uuid4() for _ in range(5)
        )
        self.scope = AsyncMock()
        self.scope.may_edit.return_value = True
        self.source = RaciObligationSource(self.obligation, self.revision, uuid4())
        self.scope.current_approved_source.return_value = self.source
        self.scope.read_designation.return_value = None
        self.repo = Mock(edit=Mock(side_effect=self.edit))

    @asynccontextmanager
    async def edit(self, **_scope: object):
        yield self.scope

    async def execute(self):
        return await MarkKeyRaciObligation(self.repo).execute(
            tenant_id=self.tenant,
            project_id=self.project,
            obligation_id=self.obligation,
            expected_source_revision_id=self.revision,
            expected_clause_id=self.source.clause_id,
            actor_id=self.actor,
        )


async def test_explicit_mark_writes_actor_exact_current_evidence_and_scope() -> None:
    f = _Fixture()
    result = await f.execute()
    assert (result.source, result.marked_by) == (f.source, f.actor)
    f.repo.edit.assert_called_once_with(
        tenant_id=f.tenant, project_id=f.project, obligation_id=f.obligation
    )
    f.scope.may_edit.assert_awaited_once_with(f.actor)
    f.scope.read_designation.assert_awaited_once_with(f.source)
    f.scope.insert_designation.assert_awaited_once_with(result)


async def test_permission_gated_before_reading_source() -> None:
    f = _Fixture()
    f.scope.may_edit.return_value = False
    with pytest.raises(KeyRaciObligationError, match="edit_forbidden"):
        await f.execute()
    f.scope.current_approved_source.assert_not_called()
    f.scope.read_designation.assert_not_called()
    f.scope.insert_designation.assert_not_called()


async def test_missing_or_unverified_source_does_not_create_a_key_target() -> None:
    f = _Fixture()
    f.scope.current_approved_source.return_value = None
    with pytest.raises(KeyRaciObligationError, match="approved_source_unavailable"):
        await f.execute()
    f.scope.insert_designation.assert_not_called()


@pytest.mark.parametrize("change", ["obligation", "revision", "clause"])
async def test_source_change_never_promotes_a_target_or_copies_the_mark(change: str) -> None:
    f = _Fixture()
    f.scope.current_approved_source.return_value = RaciObligationSource(
        uuid4() if change == "obligation" else f.obligation,
        uuid4() if change == "revision" else f.revision,
        uuid4() if change == "clause" else f.source.clause_id,
    )
    with pytest.raises(KeyRaciObligationError, match="source_changed"):
        await f.execute()
    f.scope.read_designation.assert_not_called()
    f.scope.insert_designation.assert_not_called()


async def test_retry_keeps_original_designation_and_original_editor() -> None:
    f = _Fixture()
    original = await f.execute()
    f.actor = uuid4()
    f.scope.read_designation.return_value = original
    assert await f.execute() is original
    f.scope.insert_designation.assert_awaited_once_with(original)


async def test_mismatched_existing_designation_is_not_reused() -> None:
    f = _Fixture()
    original = await f.execute()
    f.scope.read_designation.return_value = original
    f.source = RaciObligationSource(f.obligation, f.revision, uuid4())
    f.scope.current_approved_source.return_value = f.source
    with pytest.raises(KeyRaciObligationError, match="designation_mismatch"):
        await f.execute()
    f.scope.insert_designation.assert_awaited_once_with(original)
