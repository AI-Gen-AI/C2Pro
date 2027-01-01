from contextlib import asynccontextmanager
from datetime import date
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from src.core.tasks import deadline_alerts as maintenance


@pytest.mark.asyncio
@pytest.mark.parametrize("only_one", [False, True])
async def test_daily_projection_sets_the_tenant_for_each_project(monkeypatch, only_one):
    project, tenant, project_two, tenant_two = (uuid4() for _ in range(4))
    projects = [(project, tenant)]
    if not only_one:
        projects.append((project_two, tenant_two))
    listing = AsyncMock()
    listing.execute.return_value = Mock(all=lambda: projects)
    writers = [AsyncMock() for _ in projects]
    sessions = iter([listing, *writers])

    @asynccontextmanager
    async def raw_session():
        yield next(sessions)

    monkeypatch.setattr(maintenance, "get_raw_session", raw_session)
    init_db = AsyncMock()
    monkeypatch.setattr(maintenance, "init_db", init_db)
    project_refresh = AsyncMock(return_value=2)
    monkeypatch.setattr(maintenance, "reevaluate_project", project_refresh)
    as_of = date(2027, 6, 30)
    result = await maintenance._reevaluate_deadlines(as_of, project if only_one else None)
    assert result == {
        "projects": len(projects),
        "deadlines": 2 * len(projects),
        "as_of": "2027-06-30",
    }
    query = str(listing.execute.await_args.args[0])
    assert ("projects.id =" if only_one else "projects.status =") in query
    for writer, (pid, tid), refresh in zip(
        writers, projects, project_refresh.await_args_list, strict=True
    ):
        assert refresh.args == (writer, tid, pid, as_of)
        assert writer.execute.await_args.args[1] == {"tenant": str(tid)}
        writer.commit.assert_awaited_once()
    init_db.assert_awaited_once()


def test_celery_entry_resolves_clock_and_project_id(monkeypatch):
    project = uuid4()
    as_of = date(2027, 6, 30)
    monkeypatch.setattr(maintenance, "current_date", lambda: as_of)
    project_refresh = Mock(return_value=object())
    run = Mock(return_value={"projects": 1})
    monkeypatch.setattr(maintenance, "_reevaluate_deadlines", project_refresh)
    monkeypatch.setattr(maintenance, "run_async_db_task", run)
    assert maintenance.reevaluate_deadlines(project_id=str(project)) == {"projects": 1}
    project_refresh.assert_called_once_with(as_of, project)
    run.assert_called_once_with(project_refresh.return_value)
