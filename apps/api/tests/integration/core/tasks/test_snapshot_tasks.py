"""Celery snapshot task tests (ADR-015 / TASK-V3-015-05)."""

from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest

from src.core.tenants.types import TenantId
from src.temporal.domain.project_snapshot import SnapshotTrigger


class _Session:
    def __init__(self) -> None:
        self.commits = 0
        self.rollbacks = 0
        self.executed: list[str] = []

    async def execute(self, statement, params=None):
        self.executed.append(str(statement))
        return SimpleNamespace(all=lambda: [], first=lambda: None)

    async def commit(self) -> None:
        self.commits += 1

    async def rollback(self) -> None:
        self.rollbacks += 1


@pytest.mark.asyncio
async def test_write_project_snapshot_async_commits_once(monkeypatch) -> None:
    from src.core.tasks import snapshot_tasks

    session = _Session()

    @asynccontextmanager
    async def fake_raw_session():
        yield session

    class FakeWriter:
        def __init__(self, *, b10, **_kwargs) -> None:
            assert b10._cost is b10._schedule
            assert b10._cost._session is session

        async def write_snapshot(self, **kwargs):
            return SimpleNamespace(snapshot_id=uuid4(), **kwargs)

    monkeypatch.setattr(snapshot_tasks, "init_db", lambda: None)
    monkeypatch.setattr(snapshot_tasks, "get_raw_session", fake_raw_session)
    monkeypatch.setattr(snapshot_tasks, "SnapshotWriter", FakeWriter)

    result = await snapshot_tasks._write_project_snapshot_async(
        project_id=uuid4(),
        tenant_id=uuid4(),
        trigger=SnapshotTrigger.REVISION_INGESTED.value,
    )

    assert result["status"] == "ok"
    assert session.commits == 1
    assert session.rollbacks == 0
    assert any("app.current_tenant" in statement for statement in session.executed)


def test_enqueue_project_snapshot_calls_delay(monkeypatch) -> None:
    from src.core.tasks import snapshot_tasks

    calls: list[dict] = []
    monkeypatch.setattr(
        snapshot_tasks.write_project_snapshot,
        "delay",
        lambda **kwargs: calls.append(kwargs) or SimpleNamespace(id="task-1"),
    )
    project_id = uuid4()
    tenant_id = uuid4()
    source_event_id = uuid4()

    result = snapshot_tasks.enqueue_project_snapshot(
        project_id=project_id,
        tenant_id=tenant_id,
        trigger=SnapshotTrigger.REVISION_INGESTED,
        source_event_id=source_event_id,
    )

    assert result.id == "task-1"
    assert calls == [
        {
            "project_id": str(project_id),
            "tenant_id": str(tenant_id),
            "trigger": SnapshotTrigger.REVISION_INGESTED.value,
            "source_event_id": str(source_event_id),
        }
    ]


def test_write_project_snapshot_normalizes_tenant_once_at_task_boundary(monkeypatch) -> None:
    """TS-INT-TASK-SNAP-001: normalize the serialized tenant before application code."""
    from src.core.tasks import snapshot_tasks

    project_id = uuid4()
    raw_tenant_id = str(uuid4())
    normalized_tenant_id = TenantId(uuid4())
    normalize = Mock(return_value=normalized_tenant_id)
    captured: dict[str, object] = {}

    async def fake_write_project_snapshot_async(**kwargs):
        captured.update(kwargs)
        return {"status": "ok", "snapshot_id": "snapshot-1"}

    monkeypatch.setattr(snapshot_tasks, "require_tenant_id", normalize, raising=False)
    monkeypatch.setattr(
        snapshot_tasks,
        "_write_project_snapshot_async",
        fake_write_project_snapshot_async,
    )

    result = snapshot_tasks.write_project_snapshot(
        None,
        project_id=str(project_id),
        tenant_id=raw_tenant_id,
        trigger=SnapshotTrigger.REVISION_INGESTED.value,
    )

    normalize.assert_called_once_with(raw_tenant_id)
    assert captured["tenant_id"] is normalized_tenant_id
    assert result == {"status": "ok", "snapshot_id": "snapshot-1"}


@pytest.mark.asyncio
async def test_enqueue_daily_project_snapshots_async_enqueues_active_projects(
    monkeypatch,
) -> None:
    from src.core.tasks import snapshot_tasks

    tenant_id = uuid4()
    project_id = uuid4()

    class _Result:
        def all(self):
            return [(project_id, tenant_id)]

    class _DailySession(_Session):
        async def execute(self, statement):
            self.executed.append(str(statement))
            return _Result()

    session = _DailySession()

    @asynccontextmanager
    async def fake_raw_session():
        yield session

    calls: list[dict] = []
    monkeypatch.setattr(snapshot_tasks, "init_db", lambda: None)
    monkeypatch.setattr(snapshot_tasks, "get_raw_session", fake_raw_session)
    monkeypatch.setattr(
        snapshot_tasks,
        "enqueue_project_snapshot",
        lambda **kwargs: calls.append(kwargs) or SimpleNamespace(id="daily-1"),
    )

    result = await snapshot_tasks._enqueue_daily_project_snapshots_async(batch_size=10)

    assert result == {"status": "ok", "enqueued": 1}
    assert calls == [
        {
            "project_id": project_id,
            "tenant_id": tenant_id,
            "trigger": SnapshotTrigger.SCHEDULED,
            "source_event_id": None,
        }
    ]


@pytest.mark.asyncio
async def test_source_event_snapshot_takes_transaction_lock_before_writer(monkeypatch) -> None:
    """Concurrent deliveries share one DB transaction-level event lock."""
    from src.core.tasks import snapshot_tasks

    session = _Session()
    source_event_id = uuid4()
    observed: dict[str, object] = {}

    @asynccontextmanager
    async def fake_raw_session():
        yield session

    class FakeWriter:
        def __init__(self, **_kwargs) -> None:
            pass

        async def write_snapshot(self, **kwargs):
            observed["lock_seen_before_writer"] = any(
                "pg_advisory_xact_lock" in statement for statement in session.executed
            )
            return SimpleNamespace(snapshot_id=uuid4(), **kwargs)

    monkeypatch.setattr(snapshot_tasks, "init_db", lambda: None)
    monkeypatch.setattr(snapshot_tasks, "get_raw_session", fake_raw_session)
    monkeypatch.setattr(snapshot_tasks, "SnapshotWriter", FakeWriter)

    result = await snapshot_tasks._write_project_snapshot_async(
        project_id=uuid4(),
        tenant_id=TenantId(uuid4()),
        trigger=SnapshotTrigger.GRAPH_COMPLETED.value,
        source_event_id=source_event_id,
    )

    assert result["status"] == "ok"
    assert observed["lock_seen_before_writer"] is True
    # Two transaction-level locks, always in the same order (no lock cycle):
    # the per-source-event idempotency lock, then the per-project ordering lock.
    locks = [s for s in session.executed if "pg_advisory_xact_lock" in s]
    assert len(locks) == 2
    assert "'project_snapshot:'" in locks[0]
    assert "'project_snapshot_project:'" in locks[1]
    assert session.commits == 1


@pytest.mark.asyncio
async def test_stale_hitl_source_event_is_not_written(monkeypatch) -> None:
    """A delayed HITL task cannot project a superseded processing generation."""
    from src.core.tasks import snapshot_tasks

    session = _Session()
    writer_called = False

    @asynccontextmanager
    async def fake_raw_session():
        yield session

    async def stale_lineage(*_args, **_kwargs) -> bool:
        return False

    class FakeWriter:
        def __init__(self, **_kwargs) -> None:
            pass

        async def write_snapshot(self, **_kwargs):
            nonlocal writer_called
            writer_called = True
            return SimpleNamespace(snapshot_id=uuid4())

    monkeypatch.setattr(snapshot_tasks, "init_db", lambda: None)
    monkeypatch.setattr(snapshot_tasks, "get_raw_session", fake_raw_session)
    monkeypatch.setattr(snapshot_tasks, "SnapshotWriter", FakeWriter)
    monkeypatch.setattr(
        snapshot_tasks,
        "_source_event_is_current_hitl_lineage",
        stale_lineage,
    )

    result = await snapshot_tasks._write_project_snapshot_async(
        project_id=uuid4(),
        tenant_id=TenantId(uuid4()),
        trigger=SnapshotTrigger.GRAPH_COMPLETED.value,
        source_event_id=uuid4(),
    )

    assert result == {"status": "skipped_stale_hitl_lineage", "snapshot_id": ""}
    assert writer_called is False
    assert session.commits == 1
    assert session.rollbacks == 0
