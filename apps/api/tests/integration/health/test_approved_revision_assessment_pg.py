"""Health assessment of the approved revision: trigger, idempotency and carry-forward (PG)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from src.analysis.adapters.graph import project_graph
from src.coherence.application.approved_evaluation import ApprovedRevision
from src.coherence.models import Clause
from src.core.tasks.ingestion_tasks import _split_contract_into_clauses
from src.documents.adapters.parsers.pdf_file_parser import PDFFileParser
from src.health.application import approved_revision_assessment as ara
from src.health.domain.health_vector import HealthVector
from src.temporal.adapters.persistence.project_snapshot_repository import (
    SqlAlchemyProjectSnapshotRepository,
)

pytestmark = pytest.mark.asyncio

_PDF = (
    Path(__file__).resolve().parents[4]
    / "web/src/tests/e2e/test-data/pj01/contract-a.pdf"
)


def _clauses_as_ingestion_persists_them() -> tuple[Clause, ...]:
    blocks = asyncio.run(PDFFileParser().extract_text_and_offsets(_PDF))
    parsed = "\n\n".join(b["text"] for b in blocks if isinstance(b.get("text"), str)).strip()
    return tuple(
        Clause(id=f"c-{ordinal}", text=text, data={})
        for ordinal, text in enumerate(_split_contract_into_clauses(parsed))
    )


_CLAUSES = _clauses_as_ingestion_persists_them()


@pytest.fixture
def approval() -> ApprovedRevision:
    return ApprovedRevision(uuid4(), uuid4())


def _patch(monkeypatch, approval, clauses=_CLAUSES, reason=None, document_id=None):
    document_id = document_id or uuid4()
    monkeypatch.setattr(ara, "latest_contract_approval", AsyncMock(return_value=approval))
    monkeypatch.setattr(ara, "_clauses_for", AsyncMock(return_value=(document_id, clauses, reason)))
    return document_id


async def test_approval_writes_the_assessment_once_per_revision(
    db: AsyncSession, monkeypatch, approval
) -> None:
    project, tenant = uuid4(), uuid4()
    document_id = _patch(monkeypatch, approval)
    snapshots = SqlAlchemyProjectSnapshotRepository(db)

    assert await ara.run_assessment(db, project, tenant, approval) == "completed"
    assert await ara.run_assessment(db, project, tenant, approval) == "already_assessed"

    assert len(await snapshots.list_since(project, tenant, __import__("datetime").datetime(1970, 1, 1))) == 1
    latest = await snapshots.latest(project, tenant)
    assert latest is not None and ara.is_assessed(latest, approval)
    vector = HealthVector.model_validate(latest.health_vector)
    coverage = vector.single_document_coverage
    assert coverage is not None and coverage.document_id == document_id
    assert {a.category.value for a in coverage.assessments} == {
        "SCOPE", "BUDGET", "TIME", "TECHNICAL", "LEGAL", "QUALITY",
    }
    # Real values from the clauses (no AI, no findings invented): the synthetic contract has all six.
    assert {a.state.value for a in coverage.assessments} == {"present"}


async def test_a_new_approved_revision_is_assessed_again(
    db: AsyncSession, monkeypatch, approval
) -> None:
    project, tenant = uuid4(), uuid4()
    _patch(monkeypatch, approval)
    await ara.run_assessment(db, project, tenant, approval)
    newer = ApprovedRevision(uuid4(), uuid4())
    _patch(monkeypatch, newer)
    assert await ara.run_assessment(db, project, tenant, newer) == "completed"


async def test_a_superseded_delivery_writes_nothing(db: AsyncSession, monkeypatch, approval) -> None:
    project, tenant = uuid4(), uuid4()
    _patch(monkeypatch, ApprovedRevision(uuid4(), uuid4()))
    assert await ara.run_assessment(db, project, tenant, approval) == "superseded"
    assert await SqlAlchemyProjectSnapshotRepository(db).latest(project, tenant) is None


async def test_no_clauses_is_stated_unavailable_never_an_empty_coverage(
    db: AsyncSession, monkeypatch, approval
) -> None:
    project, tenant = uuid4(), uuid4()
    _patch(monkeypatch, approval, clauses=(), reason=ara.REASON_NO_CLAUSES)
    await ara.run_assessment(db, project, tenant, approval)
    latest = await SqlAlchemyProjectSnapshotRepository(db).latest(project, tenant)
    assert latest is not None and ara.is_assessed(latest, approval)
    assert latest.counts[ara.UNAVAILABLE_REASON_KEY] == ara.REASON_NO_CLAUSES
    assert HealthVector.model_validate(latest.health_vector).single_document_coverage is None


async def test_projectgraph_snapshot_does_not_erase_the_assessment(
    db: AsyncSession, monkeypatch, approval
) -> None:
    project, tenant = uuid4(), uuid4()
    _patch(monkeypatch, approval)
    await ara.run_assessment(db, project, tenant, approval)
    repo = SqlAlchemyProjectSnapshotRepository(db)
    graph_vector = ara.insufficient_data_vector(project, tenant).model_dump(mode="json")
    coherence = Mock(llm_on=False, score_reason=None, insufficient_data_reasons=[], overall_score=None)

    result = await project_graph.write_snapshot(
        {
            "snapshot_repository": repo,
            "coherence_result": coherence,
            "health_result": graph_vector,
            "project_id": project,
            "tenant_id": tenant,
            "artifacts": [],
        }
    )

    assert result["snapshot_id"] is not None
    latest = await repo.latest(project, tenant)
    assert latest is not None and latest.snapshot_id == result["snapshot_id"]
    assert ara.is_assessed(latest, approval)
    assert HealthVector.model_validate(latest.health_vector).single_document_coverage is not None
    assert await ara.run_assessment(db, project, tenant, approval) == "already_assessed"


async def test_an_approved_specification_after_a_contract_keeps_the_contract_coverage(
    db: AsyncSession, monkeypatch, approval
) -> None:
    """Contrato aprobado, luego especificación aprobada: la cobertura del contrato sigue.

    La especificación es lo último aprobado (`latest_approval`), pero no aporta cláusulas
    segmentadas: su entrega no puede dejar `single_document_coverage` en `None` ni borrar la
    clave de la revisión evaluada.
    """
    project, tenant = uuid4(), uuid4()
    document_id = _patch(monkeypatch, approval)
    snapshots = SqlAlchemyProjectSnapshotRepository(db)

    assert await ara.run_assessment(db, project, tenant, approval) == "completed"
    assessed = await snapshots.latest(project, tenant)
    assert assessed is not None
    before = HealthVector.model_validate(assessed.health_vector).single_document_coverage
    assert before is not None and before.document_id == document_id

    # Se aprueba después una especificación: es la última aprobación, no un contrato.
    specification = ApprovedRevision(uuid4(), uuid4())
    monkeypatch.setattr(ara, "latest_contract_approval", AsyncMock(return_value=approval))
    # El módulo ya no consulta «lo último aprobado»: solo el último contrato.
    assert not hasattr(ara, "latest_approval")

    assert await ara.run_assessment(db, project, tenant, specification) == "superseded"

    after_snapshot = await snapshots.latest(project, tenant)
    assert after_snapshot is not None
    assert ara.is_assessed(after_snapshot, approval)
    assert ara.UNAVAILABLE_REASON_KEY not in after_snapshot.counts
    after = HealthVector.model_validate(after_snapshot.health_vector).single_document_coverage
    assert after is not None and after.document_id == document_id
    assert {a.category.value for a in after.assessments} == {
        "SCOPE", "BUDGET", "TIME", "TECHNICAL", "LEGAL", "QUALITY",
    }
