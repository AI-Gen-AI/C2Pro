"""Health assessment trigger: enqueue after approval and from the GET, never compute there."""
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from src.coherence.application.approved_evaluation import ApprovedRevision
from src.health.application import approved_revision_assessment as ara


def _snapshot(revision=None, *, coverage=False):
    counts = {ara.ASSESSED_REVISION_KEY: str(revision)} if revision else {}
    vector = {"single_document_coverage": {"status": "complete"}} if coverage else {}
    return Mock(counts=counts, health_vector=vector)


@pytest.fixture
def wiring(monkeypatch):
    approval = ApprovedRevision(uuid4(), uuid4())
    monkeypatch.setattr(ara, "latest_contract_approval", AsyncMock(return_value=approval))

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
    monkeypatch.setattr(ara, "latest_contract_approval", AsyncMock(return_value=None))
    await ara.enqueue_if_pending(uuid4(), uuid4(), None)
    enqueue.assert_not_called()


@pytest.mark.asyncio
async def test_a_broker_outage_never_breaks_the_read(monkeypatch):
    monkeypatch.setattr(ara, "latest_contract_approval", AsyncMock(side_effect=RuntimeError("db down")))
    await ara.enqueue_if_pending(uuid4(), uuid4(), None)  # must not raise


@pytest.mark.asyncio
async def test_an_unreadable_approval_does_not_present_unverified_coverage(monkeypatch):
    """If the approval cannot be read, the coverage it would vouch for is not shown as current."""
    monkeypatch.setattr(ara, "latest_contract_approval", AsyncMock(side_effect=RuntimeError("db down")))
    assert await ara.enqueue_if_pending(uuid4(), uuid4(), _snapshot(coverage=True)) is True


@pytest.mark.asyncio
async def test_an_unreadable_approval_without_coverage_is_not_stale(monkeypatch):
    """Nothing to hide: with no coverage in the snapshot there is nothing to withhold."""
    monkeypatch.setattr(ara, "latest_contract_approval", AsyncMock(side_effect=RuntimeError("db down")))
    assert await ara.enqueue_if_pending(uuid4(), uuid4(), _snapshot()) is False


@pytest.mark.asyncio
async def test_a_superseded_coverage_is_reported_as_stale(wiring):
    """Approved B, assessed A: the caller must not present A's coverage as current."""
    _, enqueue = wiring
    superseded = await ara.enqueue_if_pending(
        uuid4(), uuid4(), _snapshot(uuid4(), coverage=True)
    )
    assert superseded is True
    enqueue.assert_called_once()


@pytest.mark.asyncio
async def test_an_approval_without_any_coverage_yet_is_not_stale(wiring):
    """Nothing to hide: the snapshot never had a coverage to present."""
    _, enqueue = wiring
    assert await ara.enqueue_if_pending(uuid4(), uuid4(), _snapshot()) is False
    enqueue.assert_called_once()


@pytest.mark.asyncio
async def test_an_assessed_approval_is_never_stale(wiring):
    approval, enqueue = wiring
    assert (
        await ara.enqueue_if_pending(uuid4(), uuid4(), _snapshot(approval.revision_id, coverage=True))
        is False
    )
    enqueue.assert_not_called()


@pytest.mark.asyncio
async def test_a_broker_outage_does_not_hide_the_stale_coverage(wiring, monkeypatch):
    """The answer survives a dispatch failure: the read endpoint still says the coverage is stale."""
    _, _enqueue = wiring
    monkeypatch.setattr(ara, "enqueue", Mock(side_effect=RuntimeError("broker down")))
    assert await ara.enqueue_if_pending(uuid4(), uuid4(), _snapshot(uuid4(), coverage=True)) is True


@pytest.mark.asyncio
async def test_carries_coverage_reads_the_vector_only():
    assert ara.carries_coverage(None) is False
    assert ara.carries_coverage(_snapshot()) is False
    assert ara.carries_coverage(_snapshot(coverage=True)) is True


@pytest.mark.asyncio
async def test_the_get_enqueues_the_contract_even_if_the_last_approval_is_a_specification(wiring):
    """La lectura de Health no confunde la última aprobación con el contrato evaluado."""
    approval, enqueue = wiring
    project, tenant = uuid4(), uuid4()

    stale = await ara.enqueue_if_pending(project, tenant, _snapshot(uuid4(), coverage=True))

    enqueue.assert_called_once_with(project, tenant, approval)
    assert stale is True, "una cobertura que no es del contrato evaluado no se presenta como actual"


@pytest.mark.asyncio
async def test_an_approved_specification_does_not_retire_the_contract_coverage(wiring):
    """Contrato aprobado y evaluado, después una especificación: la cobertura sigue vigente."""
    approval, enqueue = wiring

    assert await ara.enqueue_if_pending(
        uuid4(), uuid4(), _snapshot(approval.revision_id, coverage=True)
    ) is False
    enqueue.assert_not_called()


@pytest.mark.asyncio
async def test_a_coverage_from_another_analysis_is_not_presented_as_the_contracts(wiring):
    """Cobertura sin la clave del contrato: no se presenta como suya y se reencola A.

    Es la otra mitad del arreglo del `SnapshotWriter`: un snapshot con la cobertura de un
    análisis nuevo ya no hereda `health_approved_revision_id`, así que aquí no consta como
    evaluado, se encola el contrato aprobado y la cobertura se marca como no vigente.
    """
    approval, enqueue = wiring
    project, tenant = uuid4(), uuid4()

    stale = await ara.enqueue_if_pending(project, tenant, _snapshot(coverage=True))

    enqueue.assert_called_once_with(project, tenant, approval)
    assert stale is True
