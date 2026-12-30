"""A17 v3: recovery, duplicate delivery and late completion."""
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from src.coherence.application import approved_evaluation as a17


@pytest.mark.asyncio
async def test_lost_publication_is_recovered_by_dashboard_read(monkeypatch):
    project, tenant = uuid4(), uuid4()
    approval = a17.ApprovedRevision(uuid4(), uuid4())
    db = AsyncMock()
    monkeypatch.setattr(a17, "latest_approval", AsyncMock(return_value=approval))
    monkeypatch.setattr(a17, "load_outcome", AsyncMock(return_value=(None, None)))
    enqueue = Mock()
    monkeypatch.setattr(a17, "enqueue", enqueue)
    outcome = await a17.dashboard_evaluation(db, project, tenant)
    assert outcome == (approval, None, None)
    enqueue.assert_called_once_with(project, tenant, approval)


@pytest.mark.asyncio
async def test_duplicate_delivery_runs_one_evaluation(monkeypatch):
    project, tenant = uuid4(), uuid4()
    approval = a17.ApprovedRevision(uuid4(), uuid4())
    db = AsyncMock()
    monkeypatch.setattr(a17, "latest_approval", AsyncMock(return_value=approval))
    stored = object()
    monkeypatch.setattr(a17, "load_outcome", AsyncMock(side_effect=[(None, None), (stored, None)]))
    evaluate = AsyncMock()
    monkeypatch.setattr(a17, "evaluate", evaluate)
    assert await a17.run_evaluation(db, project, tenant, approval) == "completed"
    assert await a17.run_evaluation(db, project, tenant, approval) == "already_evaluated"
    evaluate.assert_awaited_once_with(db, project, tenant, approval)
    assert db.execute.await_count == 2  # both deliveries take the project lock
    assert "pg_advisory_xact_lock" in str(db.execute.await_args.args[0])


@pytest.mark.asyncio
async def test_late_result_is_rolled_back_and_old_delivery_skips(monkeypatch):
    project, tenant = uuid4(), uuid4()
    old = a17.ApprovedRevision(uuid4(), uuid4())
    new = a17.ApprovedRevision(uuid4(), uuid4())
    db = AsyncMock()
    monkeypatch.setattr(a17, "latest_approval", AsyncMock(side_effect=[old, new, new]))
    monkeypatch.setattr(a17, "load_outcome", AsyncMock(return_value=(None, None)))
    evaluate = AsyncMock()
    monkeypatch.setattr(a17, "evaluate", evaluate)
    assert await a17.run_evaluation(db, project, tenant, old) == "superseded"
    db.rollback.assert_awaited_once()
    assert await a17.run_evaluation(db, project, tenant, old) == "superseded"
    evaluate.assert_awaited_once()


@pytest.mark.asyncio
async def test_no_final_approval_never_dispatches(monkeypatch):
    monkeypatch.setattr(a17, "latest_approval", AsyncMock(return_value=None))
    enqueue = Mock()
    monkeypatch.setattr(a17, "enqueue", enqueue)
    assert await a17.dashboard_evaluation(AsyncMock(), uuid4(), uuid4()) == (None, None, None)
    enqueue.assert_not_called()
