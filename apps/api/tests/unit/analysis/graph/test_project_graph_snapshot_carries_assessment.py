"""A ProjectGraph snapshot must not erase the approved-revision Health assessment."""
from __future__ import annotations

from unittest.mock import Mock
from uuid import uuid4

import pytest

from src.analysis.adapters.graph import project_graph
from src.health.application import approved_revision_assessment as ara

_KEYS = (
    "single_document_coverage",
    "single_document_evidence_granularity",
    "single_document_classification_method_version",
)


class _Repo:
    def __init__(self, previous=None) -> None:
        self.previous = previous
        self.appended: list = []

    async def latest(self, _project, _tenant):
        return self.previous

    async def append_snapshot(self, snapshot):
        self.appended.append(snapshot)
        return snapshot


def _state(repo):
    project, tenant = uuid4(), uuid4()
    return {
        "snapshot_repository": repo,
        "coherence_result": Mock(
            llm_on=False, score_reason=None, insufficient_data_reasons=[], overall_score=None
        ),
        "health_result": ara.insufficient_data_vector(project, tenant).model_dump(mode="json"),
        "project_id": project,
        "tenant_id": tenant,
        "artifacts": [],
    }


def _previous(counts, coverage):
    vector = dict.fromkeys(_KEYS)
    vector["single_document_coverage"] = coverage
    vector["single_document_evidence_granularity"] = "clause"
    vector["single_document_classification_method_version"] = "clause-v2"
    return Mock(health_vector=vector, counts=counts, trigger=Mock(), snapshot_id=uuid4())


@pytest.mark.asyncio
async def test_the_assessment_and_the_key_that_identifies_it_are_carried_into_the_new_snapshot():
    revision = str(uuid4())
    repo = _Repo(_previous({ara.ASSESSED_REVISION_KEY: revision}, {"assessments": []}))

    result = await project_graph.write_snapshot(_state(repo))

    assert result["snapshot_id"] is not None
    (snapshot,) = repo.appended
    assert snapshot.counts[ara.ASSESSED_REVISION_KEY] == revision
    assert snapshot.health_vector["single_document_coverage"] == {"assessments": []}
    assert snapshot.health_vector["single_document_evidence_granularity"] == "clause"
    assert snapshot.health_vector["single_document_classification_method_version"] == "clause-v2"


@pytest.mark.asyncio
async def test_a_carried_coverage_without_a_key_does_not_invent_one():
    repo = _Repo(_previous({}, {"assessments": []}))

    await project_graph.write_snapshot(_state(repo))

    (snapshot,) = repo.appended
    assert ara.ASSESSED_REVISION_KEY not in snapshot.counts
    assert snapshot.health_vector["single_document_coverage"] == {"assessments": []}


@pytest.mark.asyncio
async def test_without_a_prior_assessment_nothing_is_carried():
    repo = _Repo(_previous({ara.ASSESSED_REVISION_KEY: str(uuid4())}, None))

    await project_graph.write_snapshot(_state(repo))

    (snapshot,) = repo.appended
    assert ara.ASSESSED_REVISION_KEY not in snapshot.counts
    assert snapshot.health_vector.get("single_document_coverage") is None
