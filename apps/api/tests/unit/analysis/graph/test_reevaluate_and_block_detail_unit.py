"""Unit coverage (no SQL) for re-evaluation, operational block detail and the
repository's blocked/coverage writers. PostgreSQL behaviour is proven in
tests/integration/test_trusted_projection_recovery.py."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from src.analysis.adapters.persistence.document_artifact_repository import (
    PROJECTION_DETAIL_ALLOWED_KEYS,
    SqlAlchemyDocumentArtifactRepository,
    validate_projection_detail,
)
from src.core.tasks import project_graph_tasks as tasks
from src.project_state.application.materialize_trusted_state import MaterializationOutcome
from src.project_state.domain.coverage import ExcludedRisk, build_risk_coverage


class _Rows:
    def __init__(self, records):
        self.records = records

    def all(self):
        return self.records


class _Session:
    def __init__(self, candidates):
        self.candidates = candidates
        self.reopened: list[dict] = []
        self.commits = 0
        self.statements: list[tuple[str, dict]] = []

    async def execute(self, stmt, params=None):
        text_sql = str(stmt)
        self.statements.append((text_sql, params))
        if "FOR UPDATE" in text_sql:
            return _Rows(self.candidates)
        self.reopened.append(params)
        return _Rows([])

    async def commit(self):
        self.commits += 1


class _Ctx:
    def __init__(self, session):
        self.session = session

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, *_):
        return False


E1 = "1" * 64
E2 = "2" * 64


def _row(state="blocked", detail=None, attempts=0):
    return SimpleNamespace(
        artifact_id=uuid4(),
        project_id=uuid4(),
        projection_state=state,
        enqueue_attempts=attempts,
        artifact_version=1,
        artifact_hash="h" * 64,
        projection_detail=detail,
    )


def _patch(monkeypatch, session, enqueue):
    monkeypatch.setattr(tasks, "init_db", AsyncMock())
    monkeypatch.setattr(tasks, "get_raw_session", lambda: _Ctx(session))
    monkeypatch.setattr(tasks, "enqueue_project_graph", enqueue)


@pytest.mark.asyncio
async def test_reevaluate_reopens_new_rows_and_records_only_operational_keys(monkeypatch) -> None:
    row = _row(state="pending", attempts=12)
    session = _Session([row])
    enqueue = AsyncMock(return_value=True)
    _patch(monkeypatch, session, enqueue)

    counts = await tasks.reevaluate_exhausted_projections(tenant_id=uuid4())

    assert counts["reopened"] == 1 and counts["enqueued"] == 1 and session.commits == 1
    detail = json.loads(session.reopened[0]["detail"])
    assert set(detail) == {"reevaluation"}
    assert detail["reevaluation"]["previous_attempts"] == 12
    validate_projection_detail(detail)


@pytest.mark.asyncio
async def test_reevaluate_skips_unchanged_blocked_and_force_overrides(monkeypatch) -> None:
    row = _row()
    fp = tasks._artifact_fingerprint(row)
    row.projection_detail = {
        "evidence_fp": E1,
        "reevaluation": {"artifact_fp": fp, "evidence_fp_at_reopen": E1},
    }
    session = _Session([row])
    enqueue = AsyncMock(return_value=False)
    _patch(monkeypatch, session, enqueue)

    skipped = await tasks.reevaluate_exhausted_projections(tenant_id=uuid4())
    assert skipped["skipped_unchanged"] == 1 and skipped["reopened"] == 0
    enqueue.assert_not_awaited()

    forced = await tasks.reevaluate_exhausted_projections(tenant_id=uuid4(), force=True)
    assert forced["reopened"] == 1 and forced["debounced"] == 1
    assert json.loads(session.reopened[-1]["detail"])["reevaluation"]["force"] is True

    # evidence changed since the last re-open => eligible again without force
    row.projection_detail["evidence_fp"] = E2
    changed = await tasks.reevaluate_exhausted_projections(tenant_id=uuid4())
    assert changed["reopened"] == 1


@pytest.mark.asyncio
async def test_reevaluate_counts_a_failed_publish_and_keeps_going(monkeypatch) -> None:
    session = _Session([_row(), _row()])
    enqueue = AsyncMock(side_effect=[ConnectionError("down"), True])
    _patch(monkeypatch, session, enqueue)
    counts = await tasks.reevaluate_exhausted_projections(tenant_id=uuid4())
    assert counts["reopened"] == 2 and counts["enqueue_failed"] == 1 and counts["enqueued"] == 1


def test_reevaluate_task_wrapper_passes_force(monkeypatch) -> None:
    seen = {}

    async def fake(**kwargs):
        seen.update(kwargs)
        return {"reopened": 0}

    monkeypatch.setattr(tasks, "reevaluate_exhausted_projections", fake)
    monkeypatch.setattr(tasks, "run_async_db_task", lambda coro: __import__("asyncio").run(coro))
    tenant = uuid4()
    tasks.reevaluate_exhausted_task(str(tenant), None, True)
    assert seen == {"tenant_id": tenant, "project_id": None, "force": True}


def test_operational_block_detail_has_no_business_text() -> None:
    coverage = build_risk_coverage(
        included=0,
        excluded=[
            ExcludedRisk(
                reason="no_anchor",
                document_id=uuid4(),
                revision_id=uuid4(),
                title="SECRET TITLE",
                clause_ref="8.2",
            )
        ],
    )
    outcome = MaterializationOutcome(
        "source_provenance_unavailable",
        0,
        0,
        1,
        1,
        coverage=coverage,
        block_reason="no_revision_bound_clauses",
        source_evidence={"bound_clauses": 0},
    )
    artifact = SimpleNamespace(document_revision_id=uuid4())
    detail = tasks._operational_block_detail(outcome, [artifact])
    validate_projection_detail(
        {**detail, "reason": "no_revision_bound_clauses", "artifact_ids": []}
    )
    assert set(detail) <= PROJECTION_DETAIL_ALLOWED_KEYS
    # `blocked_at` is a wall-clock timestamp: its digits can spell a clause
    # reference by coincidence ("...:08.252823" contains "8.2"). The business
    # text check covers the operational fields; the timestamp is already
    # constrained to ISO-8601 by the strict schema validated above.
    operational = {key: value for key, value in detail.items() if key != "blocked_at"}
    serialized = json.dumps(operational)
    assert "SECRET" not in serialized and "8.2" not in serialized
    assert detail["excluded_by_reason"] == {"no_anchor": 1}


class _RepoSession:
    def __init__(self):
        self.calls: list[tuple[str, dict]] = []

    async def execute(self, stmt, params=None):
        self.calls.append((str(stmt), params))
        return _Rows([SimpleNamespace(artifact_id=uuid4())])


@pytest.mark.asyncio
async def test_repository_mark_loaded_blocked_validates_and_adds_artifact_ids() -> None:
    session = _RepoSession()
    repo = SqlAlchemyDocumentArtifactRepository(session)  # type: ignore[arg-type]
    assert (
        await repo.mark_loaded_blocked(
            project_id=uuid4(), tenant_id=uuid4(), reason="no_revision_bound_clauses"
        )
        == 0
    )
    artifact = uuid4()
    repo._loaded_trusted_ids = [artifact]
    count = await repo.mark_loaded_blocked(
        project_id=uuid4(),
        tenant_id=uuid4(),
        reason="no_revision_bound_clauses",
        detail={"status": "source_provenance_unavailable"},
    )
    assert count == 1
    payload = json.loads(session.calls[-1][1]["detail"])
    assert (
        payload["artifact_ids"] == [str(artifact)]
        and payload["reason"] == "no_revision_bound_clauses"
    )
    with pytest.raises(ValueError):
        await repo.mark_loaded_blocked(
            project_id=uuid4(),
            tenant_id=uuid4(),
            reason="no_revision_bound_clauses",
            detail={"title": "free text"},
        )


@pytest.mark.asyncio
async def test_project_state_repository_set_risk_coverage_updates_only_the_state_row() -> None:
    from src.project_state.adapters.persistence.project_state_repository import (
        SqlAlchemyProjectStateRepository,
    )

    class _S:
        def __init__(self):
            self.executed = []
            self.flushed = 0

        async def execute(self, stmt):
            self.executed.append(str(stmt))

        async def flush(self):
            self.flushed += 1

    session = _S()
    await SqlAlchemyProjectStateRepository(session).set_risk_coverage(  # type: ignore[arg-type]
        uuid4(), uuid4(), build_risk_coverage(included=1, excluded=[])
    )
    assert len(session.executed) == 1 and session.executed[0].startswith("UPDATE project_states")
    assert session.flushed == 1
