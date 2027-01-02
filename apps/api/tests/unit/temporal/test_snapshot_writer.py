"""Tests for SnapshotWriter application service (ADR-015 / TASK-V3-015-05)."""

from __future__ import annotations

from datetime import datetime
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest

from src.analysis.domain.contracts import BudgetItem, RiskItem, WbsActivity
from src.project_state.domain.aggregate import ProjectState
from src.project_state.domain.entities import (
    Clause,
    ProjectBudgetItem,
    ProjectRisk,
    ProjectWbsActivity,
    Stakeholder,
)
from src.temporal.domain.project_snapshot import ProjectSnapshot, SnapshotTrigger


def _now() -> datetime:
    return datetime(2026, 6, 16, 9, 0, 0)


class _ProjectStateRepo:
    def __init__(self, state: ProjectState | None) -> None:
        self.state = state

    async def get(self, project_id: UUID, tenant_id: UUID) -> ProjectState | None:
        if self.state and self.state.project_id == project_id and self.state.tenant_id == tenant_id:
            return self.state
        return None


class _SnapshotRepo:
    def __init__(self, existing: list[ProjectSnapshot] | None = None) -> None:
        self.snapshots = list(existing or [])

    async def append_snapshot(self, snapshot: ProjectSnapshot) -> ProjectSnapshot:
        self.snapshots.append(snapshot)
        return snapshot

    async def latest(self, project_id: UUID, tenant_id: UUID) -> ProjectSnapshot | None:
        matches = [
            snapshot
            for snapshot in self.snapshots
            if snapshot.project_id == project_id and snapshot.tenant_id == tenant_id
        ]
        return max(matches, key=lambda snapshot: snapshot.captured_at) if matches else None

    async def list_since(
        self, project_id: UUID, tenant_id: UUID, since: datetime
    ) -> list[ProjectSnapshot]:
        return [
            snapshot
            for snapshot in self.snapshots
            if snapshot.project_id == project_id
            and snapshot.tenant_id == tenant_id
            and snapshot.captured_at >= since
        ]


def _state(project_id: UUID, tenant_id: UUID) -> ProjectState:
    from src.project_state.domain.coverage import build_risk_coverage
    from src.project_state.domain.coverage_binding import bind_coverage

    state = _unbound_state(project_id, tenant_id)
    return bind_coverage(state, build_risk_coverage(included=len(state.risks), excluded=[]))


def _unbound_state(project_id: UUID, tenant_id: UUID) -> ProjectState:
    return ProjectState(
        project_id=project_id,
        tenant_id=tenant_id,
        clauses=[Clause(entity_id=uuid4(), clause_id="C-1", text="Scope")],
        risks=[
            ProjectRisk(
                entity_id=uuid4(),
                payload=RiskItem(title="Risk", description="Risk desc"),
            )
        ],
        wbs_activities=[
            ProjectWbsActivity(
                entity_id=uuid4(),
                payload=WbsActivity(code="W-1", name="Work"),
            )
        ],
        budget_items=[
            ProjectBudgetItem(
                entity_id=uuid4(),
                payload=BudgetItem(name="Concrete", amount=10.5, currency="EUR"),
            ),
            ProjectBudgetItem(
                entity_id=uuid4(),
                payload=BudgetItem(name="Steel", amount=4.5, currency="EUR"),
            ),
        ],
        stakeholders=[Stakeholder(entity_id=uuid4(), name="Owner")],
    )


@pytest.mark.asyncio
async def test_snapshot_writer_assembles_counts_totals_and_real_health_vector() -> None:
    from src.temporal.application.snapshot_writer import SnapshotWriter

    project_id = uuid4()
    tenant_id = uuid4()
    snapshot_repo = _SnapshotRepo()
    writer = SnapshotWriter(
        project_state_repository=_ProjectStateRepo(_state(project_id, tenant_id)),
        snapshot_repository=snapshot_repo,
        clock=_now,
    )

    snapshot = await writer.write_snapshot(
        project_id=project_id,
        tenant_id=tenant_id,
        trigger=SnapshotTrigger.REVISION_INGESTED,
    )

    assert snapshot.health_vector["project_id"] == str(project_id)
    assert snapshot.health_vector["tenant_id"] == str(tenant_id)
    assert snapshot.health_vector["composite_score"] is not None
    assert snapshot.health_vector["composite_band"] != "unknown"
    assert snapshot.health_vector["composite_trend"] == "unknown"
    dimensions = {item["dimension"]: item for item in snapshot.health_vector["dimensions"]}
    assert dimensions["risk"]["score"] is not None
    assert dimensions["contract"]["score"] is not None
    assert dimensions["documentation"]["score"] is None
    assert dimensions["governance"]["score"] is None
    assert snapshot.counts == {
        "clauses": 1,
        "obligations": 0,
        "risks": 1,
        "wbs_activities": 1,
        "budget_items": 2,
        "stakeholders": 1,
        "raci": 0,
    }
    assert snapshot.totals == {"budget_amount": 15.0, "budget_amount_by_currency": {"EUR": 15.0}}
    assert snapshot_repo.snapshots == [snapshot]


@pytest.mark.asyncio
async def test_snapshot_writer_persists_composite_trend_from_prior_snapshot() -> None:
    from src.temporal.application.snapshot_writer import SnapshotWriter

    project_id = uuid4()
    tenant_id = uuid4()
    prior = ProjectSnapshot(
        snapshot_id=uuid4(),
        project_id=project_id,
        tenant_id=tenant_id,
        captured_at=datetime(2026, 6, 15, 9, 0, 0),
        trigger=SnapshotTrigger.GRAPH_COMPLETED,
        health_vector={"composite_score": 10.0},
        created_at=datetime(2026, 6, 15, 9, 0, 0),
    )
    snapshot_repo = _SnapshotRepo([prior])
    writer = SnapshotWriter(
        project_state_repository=_ProjectStateRepo(_state(project_id, tenant_id)),
        snapshot_repository=snapshot_repo,
        clock=_now,
    )

    snapshot = await writer.write_snapshot(
        project_id=project_id,
        tenant_id=tenant_id,
        trigger=SnapshotTrigger.REVISION_INGESTED,
    )

    assert snapshot.health_vector["composite_trend"] == "up"


@pytest.mark.asyncio
async def test_snapshot_writer_skips_duplicate_source_event_id() -> None:
    from src.temporal.application.snapshot_writer import SnapshotWriter

    project_id = uuid4()
    tenant_id = uuid4()
    source_event_id = uuid4()
    existing = ProjectSnapshot(
        snapshot_id=uuid4(),
        project_id=project_id,
        tenant_id=tenant_id,
        captured_at=_now(),
        trigger=SnapshotTrigger.GRAPH_COMPLETED,
        health_vector={"status": "pending_health_engine"},
        source_event_id=source_event_id,
        created_at=_now(),
    )
    snapshot_repo = _SnapshotRepo([existing])
    writer = SnapshotWriter(
        project_state_repository=_ProjectStateRepo(_state(project_id, tenant_id)),
        snapshot_repository=snapshot_repo,
        clock=_now,
    )

    snapshot = await writer.write_snapshot(
        project_id=project_id,
        tenant_id=tenant_id,
        trigger=SnapshotTrigger.GRAPH_COMPLETED,
        source_event_id=source_event_id,
    )

    assert snapshot is existing
    assert snapshot_repo.snapshots == [existing]


@pytest.mark.asyncio
async def test_snapshot_writer_skips_duplicate_scheduled_snapshot_for_same_day() -> None:
    from src.temporal.application.snapshot_writer import SnapshotWriter

    project_id = uuid4()
    tenant_id = uuid4()
    existing = ProjectSnapshot(
        snapshot_id=uuid4(),
        project_id=project_id,
        tenant_id=tenant_id,
        captured_at=_now(),
        trigger=SnapshotTrigger.SCHEDULED,
        health_vector={"status": "pending_health_engine"},
        created_at=_now(),
    )
    snapshot_repo = _SnapshotRepo([existing])
    writer = SnapshotWriter(
        project_state_repository=_ProjectStateRepo(_state(project_id, tenant_id)),
        snapshot_repository=snapshot_repo,
        clock=lambda: datetime(2026, 6, 16, 18, 0, 0),
    )

    snapshot = await writer.write_snapshot(
        project_id=project_id,
        tenant_id=tenant_id,
        trigger=SnapshotTrigger.SCHEDULED,
    )

    assert snapshot is existing
    assert snapshot_repo.snapshots == [existing]


def test_snapshot_writer_source_has_no_commit_call() -> None:
    import pathlib
    import re

    path = (
        pathlib.Path(__file__).resolve().parents[3]
        / "src"
        / "temporal"
        / "application"
        / "snapshot_writer.py"
    )
    assert not re.search(r"\.commit\s*\(", path.read_text(encoding="utf-8"))


@pytest.mark.asyncio
async def test_missing_canonical_state_is_not_misreported_as_missing_source_documents() -> None:
    """Production EPC has parsed clauses/risks but no canonical ProjectState row.

    The snapshot must explain the projection gap, not assert extraction never
    ran. No score, evidence promotion or HITL decision is manufactured.
    """
    from src.temporal.application.snapshot_writer import SnapshotWriter

    project_id = uuid4()
    tenant_id = uuid4()
    repo = _SnapshotRepo()
    writer = SnapshotWriter(
        project_state_repository=_ProjectStateRepo(None),
        snapshot_repository=repo,
        clock=_now,
    )
    snapshot = await writer.write_snapshot(
        project_id=project_id,
        tenant_id=tenant_id,
        trigger=SnapshotTrigger.GRAPH_COMPLETED,
    )
    dimensions = {row["dimension"]: row for row in snapshot.health_vector["dimensions"]}
    assert snapshot.health_vector["composite_score"] is None
    assert snapshot.coherence_subscore is None
    assert snapshot.counts["clauses"] == snapshot.counts["risks"] == 0
    for key in ("contract", "risk"):
        assert dimensions[key]["score"] is None
        assert dimensions[key]["band"] == "unknown"
        assert dimensions[key]["null_reason"] == "insufficient_evidence"
        assert dimensions[key]["evidence"] == []
        assert "canonical project state not materialized" in dimensions[key]["missing_data"][0]
    assert "no contract clauses extracted" not in dimensions["contract"]["missing_data"]
    assert "risk assessment did not run" not in dimensions["risk"]["missing_data"]
    assert repo.snapshots == [snapshot]


@pytest.mark.asyncio
async def test_present_empty_canonical_state_keeps_its_distinct_null_explanations() -> None:
    from src.temporal.application.snapshot_writer import SnapshotWriter

    project_id = uuid4()
    tenant_id = uuid4()
    state = ProjectState(project_id=project_id, tenant_id=tenant_id)
    writer = SnapshotWriter(
        project_state_repository=_ProjectStateRepo(state),
        snapshot_repository=_SnapshotRepo(),
        clock=_now,
    )
    snapshot = await writer.write_snapshot(
        project_id=project_id,
        tenant_id=tenant_id,
        trigger=SnapshotTrigger.REVISION_INGESTED,
    )
    dimensions = {row["dimension"]: row for row in snapshot.health_vector["dimensions"]}
    assert dimensions["contract"]["missing_data"] == ["no contract clauses extracted"]
    assert dimensions["risk"]["missing_data"] != [
        "canonical project state not materialized; risk assessment availability unverified"
    ]


def _prior_with_assessment(project_id: UUID, tenant_id: UUID, counts: dict) -> ProjectSnapshot:
    from src.coherence.models import Clause as CoverageClause
    from src.health.application.health_engine import assemble_health_vector
    from src.health.application.single_document_coverage import assess_single_document_coverage
    from src.health.domain.analysis_assessment import HEALTH_METHOD_CLAUSE_V2
    from src.health.domain.single_document_coverage import EvidenceGranularity

    coverage = assess_single_document_coverage(
        [CoverageClause(id="c-0", text="The Contractor shall pay 100 EUR.", data={})],
        [],
        granularity=EvidenceGranularity.CLAUSE,
    )
    vector = assemble_health_vector(
        project_id,
        tenant_id,
        signals=[],
        prior_composite=None,
        single_document_coverage=coverage,
        single_document_evidence_granularity=EvidenceGranularity.CLAUSE,
        single_document_classification_method_version=HEALTH_METHOD_CLAUSE_V2,
    )
    return ProjectSnapshot(
        snapshot_id=uuid4(),
        project_id=project_id,
        tenant_id=tenant_id,
        captured_at=datetime(2026, 6, 15, 9, 0, 0),
        trigger=SnapshotTrigger.GRAPH_COMPLETED,
        health_vector=vector.model_dump(mode="json"),
        coherence_subscore=None,
        counts=counts,
        totals={},
        source_event_id=None,
        created_at=datetime(2026, 6, 15, 9, 0, 0),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("carried_key", ["revision-1", None])
async def test_a_carried_assessment_carries_the_approved_revision_key_with_it(carried_key) -> None:
    from src.temporal.application.snapshot_writer import SnapshotWriter

    project_id, tenant_id = uuid4(), uuid4()
    counts = {"health_approved_revision_id": carried_key} if carried_key else {}
    snapshot_repo = _SnapshotRepo([_prior_with_assessment(project_id, tenant_id, counts)])
    writer = SnapshotWriter(
        project_state_repository=_ProjectStateRepo(_state(project_id, tenant_id)),
        snapshot_repository=snapshot_repo,
        clock=_now,
    )

    snapshot = await writer.write_snapshot(
        project_id=project_id, tenant_id=tenant_id, trigger=SnapshotTrigger.SCHEDULED
    )

    assert snapshot.health_vector["single_document_coverage"] is not None
    assert snapshot.counts.get("health_approved_revision_id") == carried_key


@pytest.mark.asyncio
async def test_a_dropped_assessment_drops_the_approved_revision_key() -> None:
    from src.temporal.application.snapshot_writer import SnapshotWriter

    project_id, tenant_id = uuid4(), uuid4()
    prior = _prior_with_assessment(project_id, tenant_id, {"health_approved_revision_id": "revision-1"})
    prior.health_vector["single_document_coverage"] = None  # nothing valid to carry forward
    writer = SnapshotWriter(
        project_state_repository=_ProjectStateRepo(_state(project_id, tenant_id)),
        snapshot_repository=_SnapshotRepo([prior]),
        clock=_now,
    )

    snapshot = await writer.write_snapshot(
        project_id=project_id, tenant_id=tenant_id, trigger=SnapshotTrigger.SCHEDULED
    )

    assert snapshot.health_vector["single_document_coverage"] is None
    assert "health_approved_revision_id" not in snapshot.counts


def _excluded(n: int = 1):
    from src.project_state.domain.coverage import ExcludedRisk

    return [
        ExcludedRisk(reason="unverified_quote", document_id=uuid4(), revision_id=uuid4(), title="t")
        for _ in range(n)
    ]


async def _write(state, *, prior=None, trigger=None):
    from src.temporal.application.snapshot_writer import SnapshotWriter

    snapshot = await SnapshotWriter(
        project_state_repository=_ProjectStateRepo(state),
        snapshot_repository=_SnapshotRepo(prior or []),
        clock=_now,
    ).write_snapshot(
        project_id=state.project_id,
        tenant_id=state.tenant_id,
        trigger=trigger or SnapshotTrigger.SCHEDULED,
    )
    risk = next(d for d in snapshot.health_vector["dimensions"] if d["dimension"] == "risk")
    return snapshot, risk


@pytest.mark.asyncio
async def test_first_ever_scheduled_snapshot_of_a_subset_state_reads_its_own_coverage() -> None:
    from src.project_state.domain.coverage import build_risk_coverage
    from src.project_state.domain.coverage_binding import bind_coverage

    base = _unbound_state(uuid4(), uuid4())
    state = bind_coverage(base, build_risk_coverage(included=1, excluded=_excluded(2)))
    snapshot, risk = await _write(state)  # no prior snapshot at all
    assert snapshot.health_vector["risk_coverage"]["status"] == "partial"
    assert risk["score"] is not None
    assert risk["missing_data"][0].startswith("partial risk coverage")


@pytest.mark.asyncio
async def test_all_unverified_state_without_prior_snapshot_is_never_clean_90() -> None:
    from src.project_state.domain.coverage import build_risk_coverage
    from src.project_state.domain.coverage_binding import bind_coverage

    empty = _unbound_state(uuid4(), uuid4()).model_copy(update={"risks": []})
    # (a) coverage bound and insufficient
    bound = bind_coverage(empty, build_risk_coverage(included=0, excluded=_excluded()))
    snapshot, risk = await _write(bound)
    assert risk["score"] is None and risk["missing_data"][0].startswith("insufficient")
    # (b) coverage missing entirely (legacy / not persisted): unknown, NOT 90
    snapshot, risk = await _write(empty)
    assert risk["score"] is None
    assert risk["missing_data"] == [
        "risk coverage unknown: no coverage is bound to this canonical state"
    ]
    assert snapshot.health_vector["risk_coverage"]["status"] == "unknown"


@pytest.mark.asyncio
async def test_coverage_from_an_older_state_version_is_stale_hence_unknown() -> None:
    from src.project_state.domain.coverage import build_risk_coverage
    from src.project_state.domain.coverage_binding import bind_coverage

    old = bind_coverage(
        _unbound_state(uuid4(), uuid4()), build_risk_coverage(included=1, excluded=[])
    )
    # The state moved on (another risk added, revision changed) but still
    # carries the coverage computed for the old one.
    newer = old.model_copy(
        update={"risks": [], "document_revision_ids": [uuid4()]}
    )
    snapshot, risk = await _write(newer)
    assert risk["score"] is None
    assert snapshot.health_vector["risk_coverage"]["status"] == "unknown"


@pytest.mark.asyncio
async def test_prior_snapshot_coverage_is_never_inherited() -> None:
    from src.project_state.domain.coverage import build_risk_coverage

    state = _unbound_state(uuid4(), uuid4())  # unbound
    prior = ProjectSnapshot(
        snapshot_id=uuid4(), project_id=state.project_id, tenant_id=state.tenant_id,
        captured_at=datetime(2026, 6, 15, 9, 0, 0), trigger=SnapshotTrigger.GRAPH_COMPLETED,
        health_vector={
            "composite_score": 10.0,
            "risk_coverage": build_risk_coverage(included=1, excluded=[]).model_dump(mode="json"),
        },
        created_at=datetime(2026, 6, 15, 9, 0, 0),
    )
    snapshot, risk = await _write(state, prior=[prior])
    assert risk["score"] is None
    assert snapshot.health_vector["risk_coverage"]["status"] == "unknown"

@pytest.mark.asyncio
async def test_b10_pins_cutoff_and_does_not_change_v0_composite() -> None:
    """TS-UD-HEALTH-B10-003: persist one report without affecting the v0 rollup."""
    from datetime import UTC, timedelta
    from decimal import Decimal

    from src.health.application.b10_scoring import B10ScoringService
    from src.health.domain.b10 import BudgetComparison, MoneyEvidence, RevisionEvidence
    from src.temporal.application.snapshot_writer import SnapshotWriter

    project_id, tenant_id = uuid4(), uuid4()
    exact_cutoff = _now().replace(tzinfo=UTC)
    before, after = uuid4(), uuid4()

    class Cost:
        async def read_cost(self, project, tenant, cutoff):
            assert (project, tenant, cutoff) == (project_id, tenant_id, exact_cutoff)
            return BudgetComparison(
                contracted=MoneyEvidence(
                    amount=Decimal(100),
                    currency="EUR",
                    source=RevisionEvidence(
                        revision_id=before,
                        locator="Accepted!F25",
                        observed_at=cutoff,
                    ),
                ),
                forecast=MoneyEvidence(
                    amount=Decimal(110),
                    currency="EUR",
                    source=RevisionEvidence(
                        revision_id=after,
                        locator="Estimate!F25",
                        observed_at=cutoff,
                    ),
                ),
                forecast_update_due_at=cutoff + timedelta(days=1),
                totals_complete=True,
                scope_reconciled=True,
                tax_basis_matches=True,
            )

    state = _ProjectStateRepo(_state(project_id, tenant_id))
    baseline = await SnapshotWriter(state, _SnapshotRepo(), clock=_now).write_snapshot(
        project_id,
        tenant_id,
        SnapshotTrigger.SCHEDULED,
    )
    snapshot = await SnapshotWriter(
        state, _SnapshotRepo(), clock=_now, b10=B10ScoringService(cost=Cost())
    ).write_snapshot(
        project_id,
        tenant_id,
        SnapshotTrigger.SCHEDULED,
    )
    for key in (
        "dimensions",
        "composite_score",
        "composite_band",
        "composite_trend",
        "risk_coverage",
    ):
        assert snapshot.health_vector[key] == baseline.health_vector[key]
    audit = snapshot.health_vector["b10"]
    assert audit["cutoff"] == "2026-06-16T09:00:00Z"
    assert audit["schedule"]["score"] is None
    assert audit["cost"]["score"] == 0
    assert audit["cost"]["inputs"]["contracted"]["source"]["revision_id"] == str(before)
    assert audit["cost"]["inputs"]["forecast"]["source"]["revision_id"] == str(after)


def _assessment_of_another_document():
    """Una cobertura real, del análisis nuevo, que no es la del contrato aprobado."""
    from src.coherence.models import Clause as CoverageClause
    from src.health.application.single_document_coverage import assess_single_document_coverage
    from src.health.domain.single_document_coverage import EvidenceGranularity

    return assess_single_document_coverage(
        [CoverageClause(id="b-0", text="The Supplier shall deliver 5 units.", data={})],
        [],
        granularity=EvidenceGranularity.CLAUSE,
    )


@pytest.mark.asyncio
async def test_a_new_analysis_does_not_inherit_the_approved_revision_key(monkeypatch) -> None:
    """Contrato A evaluado y después un análisis nuevo B: la cobertura de B no es de A.

    El snapshot se queda con la cobertura del análisis nuevo y SIN la clave del contrato
    aprobado, así que `is_assessed` es falso para A y el siguiente GET de Salud reevalúa A.
    Heredar la clave presentaba la cobertura de B como la del contrato A.
    """
    from src.health.domain.analysis_assessment import HEALTH_METHOD_CLAUSE_V2
    from src.health.domain.single_document_coverage import EvidenceGranularity
    from src.temporal.application import snapshot_writer as sw

    project_id, tenant_id = uuid4(), uuid4()
    prior = _prior_with_assessment(
        project_id, tenant_id, {"health_approved_revision_id": "contract-A"}
    )
    writer = sw.SnapshotWriter(
        project_state_repository=_ProjectStateRepo(_state(project_id, tenant_id)),
        snapshot_repository=_SnapshotRepo([prior]),
        clock=_now,
    )
    resolution = sw.ResolvedAssessment(
        lineage=sw.AssessmentLineage.RESOLVED,
        coverage=_assessment_of_another_document(),
        granularity=EvidenceGranularity.CLAUSE,
        method_version=HEALTH_METHOD_CLAUSE_V2,
    )
    monkeypatch.setattr(
        writer, "_resolve_single_document_coverage", AsyncMock(return_value=resolution)
    )

    snapshot = await writer.write_snapshot(
        project_id=project_id, tenant_id=tenant_id, trigger=SnapshotTrigger.GRAPH_COMPLETED
    )

    assert snapshot.health_vector["single_document_coverage"] is not None
    assert "health_approved_revision_id" not in snapshot.counts
