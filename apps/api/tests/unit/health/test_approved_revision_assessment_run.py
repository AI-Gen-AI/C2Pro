"""Approved-revision Health assessment: the write path, clause loading and the worker task (no DB)."""
from __future__ import annotations

import sys
import types
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from src.analysis.application.clause_evidence import StaleClauseEvidenceError
from src.coherence.application.approved_evaluation import ApprovedRevision
from src.coherence.models import Clause
from src.health.application import approved_revision_assessment as ara
from src.health.domain.health_vector import HealthVector
from src.health.domain.single_document_coverage import EvidenceGranularity

_ACTOR_CLAUSE = "The Contractor shall deliver the works for a total price of 100,000 EUR."


class _Repo:
    def __init__(self, latest=None) -> None:
        self._latest = latest
        self.appended: list = []

    async def latest(self, _project, _tenant):
        return self._latest

    async def append_snapshot(self, snapshot):
        self.appended.append(snapshot)
        return snapshot


def _wire(monkeypatch, approval, repo, current=None, clauses=(), reason=None, document_id=None):
    db = AsyncMock()
    monkeypatch.setattr(ara, "latest_contract_approval", AsyncMock(return_value=current or approval))
    monkeypatch.setattr(ara, "SqlAlchemyProjectSnapshotRepository", lambda _db: repo)
    monkeypatch.setattr(
        ara, "_clauses_for", AsyncMock(return_value=(document_id or uuid4(), clauses, reason))
    )
    return db


@pytest.mark.asyncio
async def test_a_superseded_delivery_writes_nothing(monkeypatch):
    approval = ApprovedRevision(uuid4(), uuid4())
    repo = _Repo()
    db = _wire(monkeypatch, approval, repo, current=ApprovedRevision(uuid4(), uuid4()))
    assert await ara.run_assessment(db, uuid4(), uuid4(), approval) == "superseded"
    assert repo.appended == []


@pytest.mark.asyncio
async def test_an_already_assessed_revision_is_not_assessed_twice(monkeypatch):
    approval = ApprovedRevision(uuid4(), uuid4())
    repo = _Repo(latest=Mock(counts={ara.ASSESSED_REVISION_KEY: str(approval.revision_id)}))
    db = _wire(monkeypatch, approval, repo)
    assert await ara.run_assessment(db, uuid4(), uuid4(), approval) == "already_assessed"
    assert repo.appended == []


@pytest.mark.asyncio
async def test_clauses_are_assessed_at_clause_granularity_and_the_revision_is_keyed(monkeypatch):
    approval = ApprovedRevision(uuid4(), uuid4())
    project, tenant, document_id = uuid4(), uuid4(), uuid4()
    repo = _Repo()
    clauses = (Clause(id="c-0", text=_ACTOR_CLAUSE, data={}),)
    db = _wire(monkeypatch, approval, repo, clauses=clauses, document_id=document_id)

    assert await ara.run_assessment(db, project, tenant, approval) == "completed"

    (snapshot,) = repo.appended
    assert snapshot.counts[ara.ASSESSED_REVISION_KEY] == str(approval.revision_id)
    assert ara.UNAVAILABLE_REASON_KEY not in snapshot.counts
    vector = HealthVector.model_validate(snapshot.health_vector)
    assert vector.single_document_coverage is not None
    assert vector.single_document_coverage.document_id == document_id
    assert vector.single_document_evidence_granularity is EvidenceGranularity.CLAUSE
    assert vector.single_document_classification_method_version is not None


@pytest.mark.asyncio
async def test_an_unavailable_assessment_states_the_reason_and_drops_an_older_coverage(monkeypatch):
    approval = ApprovedRevision(uuid4(), uuid4())
    project, tenant = uuid4(), uuid4()
    older = ara.insufficient_data_vector(project, tenant)
    previous = Mock(
        health_vector=older.model_dump(mode="json"),
        counts={ara.UNAVAILABLE_REASON_KEY: "stale", "kept": 1},
        coherence_subscore=0.5,
        totals={"t": 1},
    )
    repo = _Repo(latest=previous)
    db = _wire(monkeypatch, approval, repo, reason=ara.REASON_STALE_CLAUSES)

    assert await ara.run_assessment(db, project, tenant, approval) == "completed"

    (snapshot,) = repo.appended
    assert snapshot.counts == {
        "kept": 1,
        ara.ASSESSED_REVISION_KEY: str(approval.revision_id),
        ara.UNAVAILABLE_REASON_KEY: ara.REASON_STALE_CLAUSES,
    }
    assert snapshot.coherence_subscore == 0.5 and snapshot.totals == {"t": 1}
    assert HealthVector.model_validate(snapshot.health_vector).single_document_coverage is None


def _result(row):
    result = Mock()
    result.first.return_value = row
    return result


@pytest.mark.asyncio
async def test_no_approved_document_is_stated_as_no_clauses():
    db = AsyncMock()
    db.execute.return_value = _result(None)
    assert await ara._clauses_for(db, uuid4(), ApprovedRevision(uuid4(), uuid4())) == (
        None, (), ara.REASON_NO_CLAUSES,
    )


@pytest.mark.asyncio
async def test_a_document_that_is_not_a_contract_is_not_segmented():
    document_id = uuid4()
    db = AsyncMock()
    db.execute.return_value = _result((document_id, "schedule"))
    assert await ara._clauses_for(db, uuid4(), ApprovedRevision(uuid4(), uuid4())) == (
        document_id, (), ara.REASON_NOT_A_CONTRACT,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("outcome", "reason"),
    [
        (StaleClauseEvidenceError("stale"), ara.REASON_STALE_CLAUSES),
        ([], ara.REASON_NO_CLAUSES),
    ],
)
async def test_unusable_persisted_clauses_state_their_reason(monkeypatch, outcome, reason):
    document_id = uuid4()
    db = AsyncMock()
    db.execute.return_value = _result((document_id, "contract"))
    loader = AsyncMock(side_effect=outcome) if isinstance(outcome, Exception) else AsyncMock(return_value=outcome)
    monkeypatch.setattr(
        "src.analysis.adapters.graph.clause_evidence_loader.load_persisted_clause_evidence", loader
    )
    assert await ara._clauses_for(db, uuid4(), ApprovedRevision(uuid4(), uuid4())) == (
        document_id, (), reason,
    )


@pytest.mark.asyncio
async def test_persisted_clauses_are_adapted_for_the_assessment_bound_to_the_revision(monkeypatch):
    document_id, tenant = uuid4(), uuid4()
    approval = ApprovedRevision(uuid4(), uuid4())
    db = AsyncMock()
    db.execute.return_value = _result((document_id, "contract"))
    persisted = [Mock()]
    loader = AsyncMock(return_value=persisted)
    adapted = (Clause(id="c-0", text=_ACTOR_CLAUSE, data={}),)
    adapter = Mock(return_value=adapted)
    monkeypatch.setattr(
        "src.analysis.adapters.graph.clause_evidence_loader.load_persisted_clause_evidence", loader
    )
    monkeypatch.setattr("src.analysis.application.clause_evidence.to_coherence_clauses", adapter)

    assert await ara._clauses_for(db, tenant, approval) == (document_id, adapted, None)
    loader.assert_awaited_once_with(tenant, document_id, revision_id=approval.revision_id)
    adapter.assert_called_once_with(persisted, doc_type="contract")


def _fake_task_module(monkeypatch, apply_async):
    """``enqueue`` imports the task lazily; give it a stand-in so no broker is involved."""
    module = types.ModuleType("src.core.tasks.approved_health_assessment")
    module.assess_approved_revision = Mock(apply_async=apply_async)  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "src.core.tasks.approved_health_assessment", module)


def test_enqueue_sends_the_idempotency_key_to_the_worker(monkeypatch):
    send = Mock()
    _fake_task_module(monkeypatch, send)
    approval = ApprovedRevision(uuid4(), uuid4())
    project, tenant = uuid4(), uuid4()

    ara.enqueue(project, tenant, approval)

    send.assert_called_once_with(
        kwargs={
            "project_id": str(project),
            "tenant_id": str(tenant),
            "approved_revision_id": str(approval.revision_id),
            "artifact_id": str(approval.artifact_id),
        },
        retry=False,
    )


def test_a_broker_outage_on_enqueue_never_raises(monkeypatch):
    _fake_task_module(monkeypatch, Mock(side_effect=OSError("broker")))
    ara.enqueue(uuid4(), uuid4(), ApprovedRevision(uuid4(), uuid4()))  # must not raise


@pytest.mark.asyncio
async def test_a_failed_post_approval_dispatch_never_breaks_the_approval(monkeypatch):
    monkeypatch.setattr(ara, "latest_contract_approval", AsyncMock(side_effect=RuntimeError("db down")))
    monkeypatch.setattr(
        "src.core.database.get_session_with_tenant", Mock(side_effect=RuntimeError("db down"))
    )
    await ara.enqueue_after_approval(uuid4(), uuid4(), uuid4())  # must not raise


@pytest.mark.asyncio
async def test_the_worker_task_runs_the_assessment_inside_a_tenant_session(monkeypatch):
    from contextlib import asynccontextmanager

    from src.core.tasks import approved_health_assessment as task

    seen: dict[str, object] = {}

    @asynccontextmanager
    async def session(tenant):
        seen["tenant"] = tenant
        yield "db"

    run = AsyncMock(return_value="completed")
    monkeypatch.setattr(task, "init_db", AsyncMock())
    monkeypatch.setattr(task, "get_session_with_tenant", session)
    monkeypatch.setattr(task, "run_assessment", run)
    project, tenant, approval = uuid4(), uuid4(), ApprovedRevision(uuid4(), uuid4())

    assert await task._run(project, tenant, approval) == "completed"

    run.assert_awaited_once_with("db", project, tenant, approval)
    assert seen["tenant"] == tenant


def test_the_celery_entrypoint_parses_its_string_arguments(monkeypatch):
    from src.core.tasks import approved_health_assessment as task

    def fake_runner(awaitable):
        assert awaitable == "the-coroutine"
        return "completed"

    run = Mock(return_value="the-coroutine")
    monkeypatch.setattr(task, "run_async_db_task", fake_runner)
    monkeypatch.setattr(task, "_run", run)
    project, tenant, revision, artifact = uuid4(), uuid4(), uuid4(), uuid4()

    result = task.assess_approved_revision(
        project_id=str(project),
        tenant_id=str(tenant),
        approved_revision_id=str(revision),
        artifact_id=str(artifact),
    )

    assert result == "completed"
    run.assert_called_once_with(project, tenant, ApprovedRevision(revision, artifact))


@pytest.mark.asyncio
async def test_an_approved_specification_after_a_contract_keeps_the_contract_coverage(monkeypatch):
    """Contrato aprobado, luego especificación aprobada: la cobertura del contrato sigue.

    `latest_approval` devuelve la especificación, que es lo último aprobado, pero el objetivo
    del assessment es el último CONTRATO aprobado. La entrega de la especificación no escribe
    nada y no puede dejar la cobertura del contrato en `None`.
    """
    contract = ApprovedRevision(uuid4(), uuid4())
    specification = ApprovedRevision(uuid4(), uuid4())
    repo = _Repo()
    db = _wire(monkeypatch, contract, repo, reason=ara.REASON_NO_CLAUSES)
    assert await ara.run_assessment(db, uuid4(), uuid4(), contract) == "completed"
    written = len(repo.appended)

    # Llega la entrega de la especificación: no es el contrato, así que no toca la cobertura.
    assert await ara.run_assessment(db, uuid4(), uuid4(), specification) == "superseded"
    assert len(repo.appended) == written


@pytest.mark.asyncio
async def test_without_an_approved_contract_nothing_is_assessed_and_nothing_is_erased(monkeypatch):
    repo = _Repo()
    db = _wire(monkeypatch, ApprovedRevision(uuid4(), uuid4()), repo)
    monkeypatch.setattr(ara, "latest_contract_approval", AsyncMock(return_value=None))

    assert await ara.run_assessment(db, uuid4(), uuid4(), ApprovedRevision(uuid4(), uuid4())) == (
        "no_approved_contract"
    )
    assert repo.appended == []
