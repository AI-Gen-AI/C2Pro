"""The procurement HTTP boundary must not guess a link or expose stale evidence."""

from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException, Response

from src.procurement.adapters.http import package_plan_router as plan

pytestmark = pytest.mark.asyncio


def _repo(*, exists=True):
    item = {"wbs_node_id": uuid4(), "baseline_id": uuid4()}
    db = SimpleNamespace(scalar=AsyncMock(), commit=AsyncMock())
    repo = SimpleNamespace(db=db, scope={"tenant": uuid4(), "project": uuid4()},
                           read=AsyncMock(return_value=[item] if exists else []))
    return repo, item


async def test_need_activity_options_are_limited_to_current_scoped_links(monkeypatch):
    repo, item = _repo()
    package = uuid4()
    row = SimpleNamespace(event_id=uuid4(), verified_activity_name="Mount brackets", verified_activity_id="ACT-1",
                          source_locator="Plan!2", state="CURRENT", verified_start_date=date(2027, 2, 18))
    stale = SimpleNamespace(state="STALE_WBS")
    undated = SimpleNamespace(state="CURRENT", verified_start_date=None)
    read_links = AsyncMock(return_value=[row, undated, *([stale] * 18)])
    monkeypatch.setattr(plan, "ReadStructuredWBSLinksService", lambda db, reader: SimpleNamespace(list=read_links))
    response = Response()

    result = await plan.list_need_activities(package, response, repo=repo, reader=object())

    repo.db.scalar.assert_awaited_once()
    repo.read.assert_awaited_once_with(package)
    read_links.assert_awaited_once_with(tenant_id=repo.scope["tenant"], project_id=repo.scope["project"],
                                      filter_family="schedule", filter_node_id=item["wbs_node_id"],
                                      filter_baseline_id=item["baseline_id"], limit=20)
    assert response.headers["cache-control"] == "private, no-store"
    assert result.list_may_be_incomplete is True
    assert result.activities == [plan.NeedActivityOption(link_event_id=row.event_id, activity_name="Mount brackets",
                                                        activity="ACT-1", row_locator="Plan!2")]
    repo.db.commit.assert_not_awaited()


@pytest.mark.parametrize("case", ["valid", "other_baseline", "no_approved_baseline", "unknown_package"])
async def test_need_date_preview_checks_exact_selection_and_never_returns_stale_evidence(monkeypatch, case):
    repo, item = _repo(exists=case != "unknown_package")
    package, link, reader = uuid4(), uuid4(), object()
    milestone = SimpleNamespace(value=date(2027, 2, 18), milestone_key="ACT-1", row_locator="Plan!2",
                                link_evidence=SimpleNamespace(wbs_baseline_id=(
                                    uuid4() if case == "other_baseline" else item["baseline_id"])))
    resolve = AsyncMock(return_value=plan.NeedDateMissing.NO_APPROVED_BASELINE
                        if case == "no_approved_baseline" else milestone)
    monkeypatch.setattr(plan, "resolve_linked_approved_need_date", resolve)
    response = Response()

    if case == "unknown_package":
        with pytest.raises(HTTPException) as exc_info:
            await plan.preview_need_date(package, link, response, repo=repo, reader=reader)
        assert exc_info.value.status_code == 404
        resolve.assert_not_awaited()
    else:
        result = await plan.preview_need_date(package, link, response, repo=repo, reader=reader)
        resolve.assert_awaited_once()
        call = resolve.await_args
        assert call.args == (repo.db,)
        assert call.kwargs["link_event_id"] == link
        assert call.kwargs["tenant_id"] == repo.scope["tenant"]
        assert call.kwargs["project_id"] == repo.scope["project"]
        assert call.kwargs["wbs_node_id"] == item["wbs_node_id"]
        assert call.kwargs["reader"] is reader
        assert call.kwargs["cutoff"].utcoffset().total_seconds() == 0
        if case == "valid":
            assert result == plan.NeedDatePreview(needed_on_site=milestone.value, activity="ACT-1", row_locator="Plan!2")
        else:
            expected = (plan.NeedDateMissing.UNVERIFIED_LINK if case == "other_baseline"
                        else plan.NeedDateMissing.NO_APPROVED_BASELINE)
            assert result == plan.NeedDatePreview(missing_reason=expected)
    assert response.headers["cache-control"] == "private, no-store"
    repo.db.commit.assert_not_awaited()
