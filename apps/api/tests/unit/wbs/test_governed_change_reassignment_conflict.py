"""The WBS apply endpoint answers 409, never 500, when a procurement link blocks the new baseline."""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError

from src.core.exceptions import C2ProException
from src.wbs.adapters.http.governed_change_router import WBSDecisionRequest, approve_wbs_change_set

_DIGEST = "sha256:" + "a" * 64
_REASSIGNMENT_CONSTRAINTS = (
    "trg_procurement_baseline_require_links",
    "trg_procurement_baseline_require_extra_links",
    "fk_procurement_package_current_wbs",
)


class _Constraint(Exception):
    def __init__(self, constraint_name: str) -> None:
        super().__init__(constraint_name)
        self.constraint_name = constraint_name


def _integrity_error(constraint_name: str) -> IntegrityError:
    orig = Exception("driver error")
    orig.__cause__ = _Constraint(constraint_name)
    return IntegrityError("INSERT INTO wbs_baselines ...", {}, orig)


class _Session:
    def __init__(self, error: IntegrityError) -> None:
        self.error = error
        self.rolled_back = False

    async def commit(self) -> None:
        raise self.error

    async def rollback(self) -> None:
        self.rolled_back = True


class _Service:
    def __init__(self, constraint_name: str) -> None:
        self.session = _Session(_integrity_error(constraint_name))

    async def approve(self, **kwargs: object) -> SimpleNamespace:
        return SimpleNamespace(change_set_id=kwargs["change_set_id"])


def _user() -> SimpleNamespace:
    return SimpleNamespace(id=uuid4(), tenant_id=str(uuid4()), role="admin")


async def _approve(service: _Service) -> None:
    await approve_wbs_change_set(
        project_id=uuid4(),
        change_set_id=uuid4(),
        body=WBSDecisionRequest(expected_revision=2, expected_digest=_DIGEST),
        current_user=_user(),
        service=service,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("constraint_name", _REASSIGNMENT_CONSTRAINTS)
async def test_a_blocking_procurement_link_answers_409(constraint_name: str) -> None:
    service = _Service(constraint_name)

    with pytest.raises(C2ProException) as caught:
        await _approve(service)

    assert caught.value.status_code == 409
    assert caught.value.code == "PROCUREMENT_WBS_REASSIGNMENT_REQUIRED"
    assert service.session.rolled_back is True


@pytest.mark.asyncio
async def test_any_other_integrity_error_is_not_mistaken_for_a_reassignment() -> None:
    service = _Service("uq_wbs_baselines_project_baseline_no")

    with pytest.raises(IntegrityError):
        await _approve(service)

    assert service.session.rolled_back is False
