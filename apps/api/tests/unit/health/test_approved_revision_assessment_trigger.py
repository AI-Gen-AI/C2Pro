"""Health assessment trigger: enqueue after approval and from the GET, never compute there."""
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from src.coherence.application.approved_evaluation import ApprovedRevision
from src.health.application import approved_revision_assessment as ara


def _snapshot(revision=None):
    counts = {ara.ASSESSED_REVISION_KEY: str(revision)} if revision else {}
    return Mock(counts=counts)


@pytest.fixture
def wiring(monkeypatch):
    approval = ApprovedRevision(uuid4(), uuid4())
    monkeypatch.setattr(ara, "latest_approval", AsyncMock(return_value=approval))

    @asynccontextmanager
    async def session(_tenant):
        yield AsyncMock()

    monkeypatch.setattr("src.core.database.get_session_with_tenant", session)
    enqueue = Mock()
    monkeypatch.setattr(ara, "enqueue", enqueue)
    return approval, enqueue


@pytest.mark.asyncio
async def test_get_enqueues_when_the_approved_revision_has_no_assessment(wiring):
    approval, enqueue = wiring
    project, tenant = uuid4(), uuid4()
    await ara.enqueue_if_pending(project, tenant, _snapshot())
    enqueue.assert_called_once_with(project, tenant, approval)


@pytest.mark.asyncio
async def test_get_does_not_enqueue_once_assessed(wiring):
    approval, enqueue = wiring
    await ara.enqueue_if_pending(uuid4(), uuid4(), _snapshot(approval.revision_id))
    enqueue.assert_not_called()


@pytest.mark.asyncio
async def test_a_stale_assessment_of_an_older_revision_is_enqueued_again(wiring):
    _, enqueue = wiring
    await ara.enqueue_if_pending(uuid4(), uuid4(), _snapshot(uuid4()))
    enqueue.assert_called_once()


@pytest.mark.asyncio
async def test_post_approval_dispatch_only_for_the_approved_artifact(wiring):
    approval, enqueue = wiring
    await ara.enqueue_after_approval(uuid4(), uuid4(), uuid4())
    enqueue.assert_not_called()
    await ara.enqueue_after_approval(uuid4(), uuid4(), approval.artifact_id)
    enqueue.assert_called_once()


@pytest.mark.asyncio
async def test_no_approval_never_dispatches(wiring, monkeypatch):
    _, enqueue = wiring
    monkeypatch.setattr(ara, "latest_approval", AsyncMock(return_value=None))
    await ara.enqueue_if_pending(uuid4(), uuid4(), None)
    enqueue.assert_not_called()


@pytest.mark.asyncio
async def test_a_broker_outage_never_breaks_the_read(monkeypatch):
    monkeypatch.setattr(ara, "latest_approval", AsyncMock(side_effect=RuntimeError("db down")))
    await ara.enqueue_if_pending(uuid4(), uuid4(), None)  # must not raise
