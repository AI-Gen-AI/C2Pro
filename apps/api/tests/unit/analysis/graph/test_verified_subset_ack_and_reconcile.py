"""JV1: ack/terminal-block semantics and reconciler hardening (no SQL)."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from src.analysis.domain.contracts import DocumentArtifact
from src.project_state.application.materialize_trusted_state import MaterializationOutcome
from src.project_state.domain.aggregate import ProjectState
from src.project_state.domain.coverage import ExcludedRisk, build_risk_coverage


class _Graph:
    async def ainvoke(self, state):
        return {**state}


class _Repo:
    def __init__(self, artifacts):
        self.artifacts = artifacts
        self.acks = 0
        self.blocks: list[dict] = []

    async def list_trusted_for_project(self, *, project_id, tenant_id):
        return self.artifacts

    async def mark_loaded_projected(self, **_kwargs):
        self.acks += 1
        return 1

    async def mark_loaded_blocked(self, **kwargs):
        self.blocks.append(kwargs)
        return 1


def _coverage():
    return build_risk_coverage(
        included=1,
        excluded=[
            ExcludedRisk(
                reason="unverified_quote", document_id=uuid4(), revision_id=uuid4(), title="t"
            )
        ],
    )


async def _run(monkeypatch, outcome, state_factory=None):
    from src.core.tasks import project_graph_tasks as tasks

    project_id, tenant_id, rev = uuid4(), uuid4(), uuid4()
    artifact = DocumentArtifact(
        document_id=str(uuid4()), document_revision_id=str(rev), doc_type="contract"
    )
    repo = _Repo([artifact])
    state = (
        ProjectState(project_id=project_id, tenant_id=tenant_id, document_revision_ids=[rev])
        if state_factory
        else None
    )

    async def materialize(_trusted):
        return outcome, state

    monkeypatch.setattr(tasks, "build_project_graph", lambda: _Graph())
    result = await tasks.run_project_graph_once(
        project_id=project_id,
        tenant_id=tenant_id,
        artifact_repository=repo,
        canonical_state_materializer=materialize,
    )
    return result, repo


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["created", "unchanged", "selective_projection_read_only"])
async def test_partial_coverage_state_acks_the_obligation(monkeypatch, status) -> None:
    outcome = MaterializationOutcome(status, 3, 1, 1, 1, coverage=_coverage())
    result, repo = await _run(monkeypatch, outcome, state_factory=True)
    assert result["status"] == "ok"
    assert repo.acks == 1 and repo.blocks == []
    assert result["canonical_state_materialization"]["coverage"]["status"] == "partial"


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["source_provenance_unavailable", "reconciliation_required"])
async def test_true_block_is_terminal_with_reason_and_not_acked(monkeypatch, status) -> None:
    outcome = MaterializationOutcome(
        status, 0, 0, 1, 0, block_reason="no_revision_bound_clauses"
    )
    result, repo = await _run(monkeypatch, outcome)
    assert result["status"] == "partial_canonical_state"
    assert repo.acks == 0
    assert len(repo.blocks) == 1
    assert repo.blocks[0]["reason"] == "no_revision_bound_clauses"
    assert result["blocked_obligations"] == 1


@pytest.mark.asyncio
async def test_legacy_repository_without_blocked_support_still_works(monkeypatch) -> None:
    from src.core.tasks import project_graph_tasks as tasks

    class Legacy:
        async def list_trusted_for_project(self, **_):
            return [DocumentArtifact(document_id=str(uuid4()), doc_type="contract")]

    async def materialize(_t):
        return MaterializationOutcome("source_provenance_unavailable", 0, 0, 1, 0), None

    monkeypatch.setattr(tasks, "build_project_graph", lambda: _Graph())
    result = await tasks.run_project_graph_once(
        project_id=uuid4(),
        tenant_id=uuid4(),
        artifact_repository=Legacy(),
        canonical_state_materializer=materialize,
    )
    assert result["blocked_obligations"] == 0


# -- reconciler ---------------------------------------------------------------


class _Rows:
    def __init__(self, records):
        self.records = records

    def all(self):
        return self.records


class _Session:
    def __init__(self, records):
        self.records = records
        self.touches: list[dict] = []

    async def execute(self, stmt, params=None):
        if "SELECT tenant_id, project_id" in str(stmt):
            return _Rows(self.records)
        self.touches.append(params)
        return _Rows([])

    async def commit(self):
        return None


class _Ctx:
    def __init__(self, session):
        self.session = session

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, *_):
        return False


@pytest.mark.asyncio
async def test_debounced_enqueue_does_not_consume_an_attempt(monkeypatch) -> None:
    from src.core.tasks import project_graph_tasks as tasks

    tenant, project = uuid4(), uuid4()
    session = _Session([SimpleNamespace(tenant_id=tenant, project_id=project, attempts=3)])
    monkeypatch.setattr(tasks, "init_db", AsyncMock())
    monkeypatch.setattr(tasks, "get_raw_session", lambda: _Ctx(session))
    monkeypatch.setattr(tasks, "is_project_graph_enabled", AsyncMock(return_value=True))
    monkeypatch.setattr(tasks, "enqueue_project_graph", AsyncMock(return_value=False))
    counts = await tasks.reconcile_trusted_projections()
    assert counts["debounced"] == 1 and counts["enqueued"] == 0
    assert session.touches[0]["increment"] == 0


def test_reconciler_counts_attempts_per_artifact_not_max_per_project() -> None:
    from src.core.tasks import project_graph_tasks as tasks

    select_sql = str(tasks._PENDING_PROJECTIONS_SQL)
    assert "min(enqueue_attempts)" in select_sql and "max(enqueue_attempts)" not in select_sql
    assert "enqueue_attempts < :max_attempts" in str(tasks._TOUCH_PENDING_SQL)


def test_reevaluate_task_is_registered_and_routed() -> None:
    from src.core.tasks import project_graph_tasks as tasks
    from src.core.tasks.queues import QUEUE_MAINTENANCE, TASK_QUEUES

    assert callable(tasks.reevaluate_exhausted_task)
    assert TASK_QUEUES["project_graph.reevaluate_exhausted"] == QUEUE_MAINTENANCE
