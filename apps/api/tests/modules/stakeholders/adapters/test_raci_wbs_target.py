"""TS-JV1-RACI-WBS-TARGET-001: read only within the locked row-edit scope."""

from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from src.stakeholders.adapters.persistence.raci_wbs_target import lock_current_raci_work_package


async def test_reads_exact_current_scope_after_project_lock() -> None:
    tenant, project, node, baseline = (uuid4() for _ in range(4))
    db = AsyncMock()
    db.scalar.side_effect = [project, baseline]
    assert (
        await lock_current_raci_work_package(db, tenant_id=tenant, project_id=project, node_id=node)
        == baseline
    )
    lock, read = db.scalar.await_args_list
    assert "FOR KEY SHARE" in str(lock.args[0])
    assert lock.args[1] == {"tenant": tenant, "project": project}
    assert read.args[1] == {"tenant": tenant, "project": project, "node": node}
    db.commit.assert_not_called()


async def test_scope_miss_does_not_read_target() -> None:
    db = AsyncMock()
    db.scalar.return_value = None
    assert (
        await lock_current_raci_work_package(
            db, tenant_id=uuid4(), project_id=uuid4(), node_id=uuid4()
        )
        is None
    )
    db.scalar.assert_awaited_once()


async def test_lock_error_is_not_treated_as_no_target_or_retried_without_lock() -> None:
    db = AsyncMock()
    db.scalar.side_effect = TimeoutError
    with pytest.raises(TimeoutError):
        await lock_current_raci_work_package(
            db, tenant_id=uuid4(), project_id=uuid4(), node_id=uuid4()
        )
    db.scalar.assert_awaited_once()
