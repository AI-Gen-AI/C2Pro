"""project_graph.run must return a JSON-serializable summary (Celery result backend).

Production regression: Celery raised
``EncodeError(TypeError('Object of type NodeResult is not JSON serializable'))``
because the task returned the raw ``NodeResult`` models. Persistence and the
trusted-projection acknowledgement already happened before the return, so the
only casualty was the recorded task state (FAILURE).
"""

from __future__ import annotations

import json
from uuid import uuid4

import pytest
from kombu.utils.json import dumps as kombu_dumps

from src.analysis.domain.contracts import DocumentArtifact
from src.analysis.domain.node_result import ErrorRecord, NodeResult, NodeStatus


class _Artifacts:
    def __init__(self, artifacts: list[DocumentArtifact]) -> None:
        self.artifacts = artifacts
        self.projected_calls = 0
        self.pending = len(artifacts)  # models trusted_projection_index 'pending' rows

    async def list_trusted_for_project(self, **_kwargs):
        return self.artifacts

    async def mark_loaded_projected(self, **_kwargs):
        self.projected_calls += 1
        acknowledged, self.pending = self.pending, 0
        return acknowledged


class _Graph:
    async def ainvoke(self, state):
        return {
            **state,
            "snapshot_id": uuid4(),
            "node_results": [
                NodeResult(node="cross_doc_coherence", status=NodeStatus.OK, data={"x": object()}),
                NodeResult(
                    node="format_output",
                    status=NodeStatus.DEGRADED,
                    data=None,
                    degradation_reason="score unavailable",
                    confidence=0.5,
                ),
                NodeResult(
                    node="change_impact",
                    status=NodeStatus.SKIPPED,
                    error=ErrorRecord(node="change_impact", error_type="X", message="m"),
                ),
            ],
        }


def _artifact() -> DocumentArtifact:
    return DocumentArtifact(
        document_id=str(uuid4()), document_revision_id=str(uuid4()), doc_type="contract"
    )


async def _run(monkeypatch, repo):
    from src.core.tasks import project_graph_tasks

    monkeypatch.setattr(project_graph_tasks, "build_project_graph", lambda: _Graph())
    return await project_graph_tasks.run_project_graph_once(
        project_id=uuid4(),
        tenant_id=uuid4(),
        artifact_repository=repo,
        snapshot_repository=object(),
    )


@pytest.mark.asyncio
async def test_task_result_is_json_serializable_with_node_results(monkeypatch):
    result = await _run(monkeypatch, _Artifacts([_artifact()]))

    json.dumps(result)  # plain json
    kombu_dumps(result)  # exactly what Celery's json result serializer uses
    assert result["node_result_count"] == 3
    summaries = result["node_results"]
    assert [s["node"] for s in summaries] == ["cross_doc_coherence", "format_output", "change_impact"]
    assert [s["status"] for s in summaries] == ["ok", "degraded", "skipped"]
    assert all("data" not in s for s in summaries)  # no domain payloads in the result


@pytest.mark.asyncio
async def test_successful_run_acknowledges_projection_so_reconciler_has_nothing_pending(
    monkeypatch,
):
    repo = _Artifacts([_artifact()])
    result = await _run(monkeypatch, repo)

    # Acknowledgement happens inside the run, before (and independent of) the
    # Celery result store: the pending obligation is cleared, not left to exhaust.
    assert result["status"] == "ok"
    assert result["projected_obligations"] == 1
    assert repo.projected_calls == 1
    assert repo.pending == 0
    json.dumps(result)
