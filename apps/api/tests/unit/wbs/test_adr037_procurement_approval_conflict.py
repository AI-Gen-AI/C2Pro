from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError

from src.core.auth.models import UserRole
from src.core.exceptions import C2ProException
from src.wbs.adapters.http import governed_change_router as router


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "constraint",
    ["trg_procurement_baseline_require_links", "fk_procurement_package_current_wbs", "unrelated", None],
)
async def test_approval_only_maps_procurement_link_conflicts(constraint, monkeypatch):
    orig = RuntimeError("integrity check failed")
    if constraint:
        cause = ValueError("constraint failed")
        cause.constraint_name = constraint
        orig.__cause__ = cause
    error = IntegrityError("COMMIT", {}, orig)
    service = SimpleNamespace(approve=AsyncMock(), session=AsyncMock())
    service.session.commit.side_effect = error
    enqueue = AsyncMock()
    monkeypatch.setattr(router, "enqueue_baseline_snapshot", enqueue)
    expected = C2ProException if constraint and constraint != "unrelated" else IntegrityError
    with pytest.raises(expected) as raised:
        await router.approve_wbs_change_set(
            uuid4(), uuid4(), router.WBSDecisionRequest(expected_revision=1, expected_digest="sha256:" + "1" * 64),
            SimpleNamespace(id=uuid4(), tenant_id=uuid4(), role=UserRole.ADMIN), service,
        )
    if expected is C2ProException:
        assert raised.value.status_code == 409
        assert raised.value.code == "PROCUREMENT_WBS_REASSIGNMENT_REQUIRED"
        service.session.rollback.assert_awaited_once_with()
    else:
        assert raised.value is error
        service.session.rollback.assert_not_awaited()
    enqueue.assert_not_called()
