"""TS-UD-HEALTH-018-005 - Tier-2 ProjectGraph health node wiring."""

from __future__ import annotations

from uuid import uuid4

import pytest

from src.analysis.adapters.graph.project_coherence_result import ProjectCoherenceResult
from src.analysis.domain.contracts import DocumentArtifact, RiskItem, Severity
from src.analysis.domain.documentation_health import DocumentationHealthSignal
from src.analysis.domain.node_result import NodeStatus
from src.health.domain.health_vector import HealthDimension


def _artifact(
    documentation_health_signal: DocumentationHealthSignal | None = None,
) -> DocumentArtifact:
    return DocumentArtifact(
        document_id="doc-1",
        document_revision_id=str(uuid4()),
        doc_type="contract",
        document_category="LEGAL",
        documentation_health_signal=documentation_health_signal,
        extracted_risks=[
            RiskItem(
                title="Risk",
                description="Risk description",
                severity=Severity.LOW,
            )
        ],
    )


@pytest.mark.asyncio
async def test_project_graph_health_node_populates_health_result_from_artifacts() -> None:
    from src.analysis.adapters.graph.project_graph import health

    result = health(
        {
            "project_id": uuid4(),
            "tenant_id": uuid4(),
            "artifacts": [_artifact()],
            "coherence_result": ProjectCoherenceResult(
                overall_score=80,
                category_scores={},
                signal_count=1,
                finding_count=0,
                artifact_count=1,
                llm_on=False,
            ),
            "node_results": [],
        }
    )

    health_result = result["health_result"]
    assert health_result["composite_score"] is not None
    dimensions = {item["dimension"]: item for item in health_result["dimensions"]}
    assert dimensions[HealthDimension.RISK.value]["score"] is not None
    assert dimensions[HealthDimension.CONTRACT.value]["score"] is None
    assert dimensions[HealthDimension.DOCUMENTATION.value]["score"] is None
    assert dimensions[HealthDimension.GOVERNANCE.value]["score"] is None
    assert result["node_results"][0].status is NodeStatus.OK


@pytest.mark.asyncio
async def test_project_graph_health_node_consumes_documentation_health_signal() -> None:
    """TS-ADR-013-GRAPH-001 - Degraded Tier-1 signal reaches Tier-2 documentation health."""
    from src.analysis.adapters.graph.project_graph import health

    result = health(
        {
            "project_id": uuid4(),
            "tenant_id": uuid4(),
            "artifacts": [
                _artifact(
                    DocumentationHealthSignal(
                        total_count=2,
                        failed_count=0,
                        degraded_count=1,
                        skipped_count=0,
                        degraded_nodes=["human_interrupt"],
                    )
                )
            ],
            "coherence_result": None,
            "node_results": [],
        }
    )

    dimensions = {item["dimension"]: item for item in result["health_result"]["dimensions"]}
    documentation = dimensions[HealthDimension.DOCUMENTATION.value]
    assert documentation["score"] is not None
    assert documentation["band"] != "unknown"
    assert documentation["missing_data"] == []


@pytest.mark.asyncio
async def test_project_graph_health_node_degrades_without_crashing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.analysis.adapters.graph import project_graph

    def _explode(*_args: object, **_kwargs: object) -> object:
        raise RuntimeError("health engine unavailable")

    monkeypatch.setattr(project_graph, "assemble_health_vector", _explode, raising=False)
    result = project_graph.health(
        {
            "project_id": uuid4(),
            "tenant_id": uuid4(),
            "artifacts": [_artifact()],
            "coherence_result": None,
            "node_results": [],
        }
    )

    assert result["health_result"] is None
    assert result["node_results"][0].status is NodeStatus.DEGRADED


def test_trusted_canonical_state_supplies_contract_and_source_bound_risk_health() -> None:
    """A trusted revision changes Health only, not global Coherence or HITL."""
    from src.analysis.adapters.graph.project_graph import health
    from src.project_state.domain.aggregate import ProjectState
    from src.project_state.domain.entities import Clause, ProjectRisk

    project_id, tenant_id, rev = uuid4(), uuid4(), uuid4()
    state = ProjectState(
        project_id=project_id,
        tenant_id=tenant_id,
        document_revision_ids=[rev],
        clauses=[
            Clause(
                entity_id=uuid4(),
                source_revision_id=rev,
                clause_id="8.2",
                text="Delay damages capped at 10 percent",
            )
        ],
        risks=[
            ProjectRisk(
                entity_id=uuid4(),
                source_revision_id=rev,
                payload=RiskItem(
                    title="Delay damages", description="Cap at 10%", severity=Severity.HIGH
                ),
            )
        ],
    )
    from src.project_state.domain.coverage import build_risk_coverage
    from src.project_state.domain.coverage_binding import bind_coverage

    state = bind_coverage(state, build_risk_coverage(included=1, excluded=[]))
    result = health(
        {
            "project_id": project_id,
            "tenant_id": tenant_id,
            "artifacts": [_artifact()],
            "canonical_project_state": state,
            "canonical_materialization_status": "created",
            "coherence_result": None,
            "node_results": [],
        }
    )
    assert result["node_results"][0].status is NodeStatus.OK
    dims = {row["dimension"]: row for row in result["health_result"]["dimensions"]}
    assert dims["contract"]["score"] is not None
    assert dims["risk"]["score"] is not None
    assert dims["governance"]["score"] is None
    assert result["health_result"]["composite_score"] is not None


@pytest.mark.parametrize(
    "blocked",
    ["no_trusted_artifacts", "source_provenance_unavailable", "reconciliation_required"],
)
def test_blocked_canonical_state_never_scores_unverified_risks_or_empty_as_clean(
    blocked: str,
) -> None:
    from src.analysis.adapters.graph.project_graph import health

    result = health(
        {
            "project_id": uuid4(),
            "tenant_id": uuid4(),
            "artifacts": [_artifact()],
            "canonical_materialization_status": blocked,
            "coherence_result": None,
            "node_results": [],
        }
    )
    dims = {row["dimension"]: row for row in result["health_result"]["dimensions"]}
    assert dims["risk"]["score"] is None
    assert dims["contract"]["score"] is None
    assert blocked in dims["risk"]["missing_data"][0]
    assert blocked in dims["contract"]["missing_data"][0]
    assert result["health_result"]["composite_score"] is None


def test_mixed_artifact_confidence_is_not_critique_assessed() -> None:
    from src.analysis.adapters.graph.project_graph import health

    unassessed = _artifact().model_copy(update={"confidence_score": None})
    assessed = _artifact().model_copy(update={"confidence_score": 0.9})
    result = health(
        {
            "project_id": uuid4(),
            "tenant_id": uuid4(),
            "artifacts": [unassessed, assessed],
            "coherence_result": None,
            "node_results": [],
        }
    )
    risk = {r["dimension"]: r for r in result["health_result"]["dimensions"]}["risk"]
    assert "critique not assessed" in risk["missing_data"]
    assert risk["confidence"] <= 0.3
