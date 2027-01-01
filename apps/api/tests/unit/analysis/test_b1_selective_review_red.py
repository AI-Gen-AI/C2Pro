"""ADR-034 boundary regressions, synthetic data only."""
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from src.analysis.domain.enums import AlertSeverity
from src.coherence.alert_generator import AlertGenerator

pytestmark = pytest.mark.unit


@pytest.fixture
def selective(monkeypatch):
    monkeypatch.setenv("C2PRO_SELECTIVE_REVIEW", "1")
    monkeypatch.setenv("C2PRO_N4_ENGINE", "review_global_v1")


def _risk(title="Synthetic risk", severity="HIGH"):
    return {
        "title": title, "description": "Synthetic contractual interpretation",
        "category": "general", "severity": None,
        "severity_proposed": severity, "severity_status": "PROPOSED_UNVALIDATED",
        "finding_type": "RIESGO", "epc_control_id": "EPC-02",
        "cross_check_status": "VERIFIED",
        "verification_citations": [{
            "text": "Synthetic clause", "status": "VERIFIED_EXACT",
            "actual_page": 1, "original_spans": [{"page": 1, "start": 0, "end": 16}],
            "analysis_span": [0, 16],
        }],
    }


@pytest.mark.parametrize("severity,expected", [
    ("CRITICAL", AlertSeverity.CRITICAL),
    ("HIGH", AlertSeverity.HIGH),
    ("MEDIUM", AlertSeverity.MEDIUM),
])
def test_b1_proposed_severity_not_downgraded(selective, severity, expected):
    [alert] = AlertGenerator(project_id=uuid4()).generate_risk_alerts([_risk(severity=severity)])
    assert alert.severity == expected
    assert alert.alert_metadata["raw"]["severity"] is None
    assert alert.alert_metadata["raw"]["severity_status"] == "PROPOSED_UNVALIDATED"


@pytest.mark.asyncio
async def test_b1_non_gated_completion_cannot_trust_unconfirmed_risks(selective, monkeypatch):
    from src.analysis.application import document_artifact_completion as completion
    from src.analysis.domain.trust import StaleCandidateError

    session = MagicMock()
    session.execute = AsyncMock()
    session.commit = AsyncMock()
    session.rollback = AsyncMock()
    save = AsyncMock()

    @asynccontextmanager
    async def session_factory():
        yield session

    enqueue = AsyncMock()
    monkeypatch.setattr(completion, "init_db", AsyncMock())
    monkeypatch.setattr(completion, "fence_current", AsyncMock())
    monkeypatch.setattr(completion, "get_raw_session", session_factory)
    monkeypatch.setattr(completion, "SqlAlchemyDocumentArtifactRepository",
                        lambda session: MagicMock(save=save))
    monkeypatch.setattr(completion, "enqueue_project_graph", enqueue)
    run_id, revision = uuid4(), uuid4()
    state = {
        "tenant_id": str(uuid4()), "project_id": str(uuid4()), "document_id": str(uuid4()),
        "document_revision_id": str(revision), "doc_type": "contract",
        "human_approval_required": False, "selective_review_completed": True, "extracted_risks": [_risk(f"Synthetic {n}") for n in range(38)],
        "n4_incremental_run_id": str(run_id),
        "n4_review_diagnostics": {"schema": "n4_review_diagnostics/v1", "engine": "review_global_v1",
                                  "run_id": str(run_id), "complete": True},
    }
    # The legacy hook must never persist or promote a selective candidate.
    await completion._persist_artifact(state)
    save.assert_not_awaited()
    state.pop("selective_review_completed")
    with pytest.raises(StaleCandidateError, match="SELECTIVE"):
        await completion._persist_artifact(state)
    save.assert_not_awaited()
    enqueue.assert_not_awaited()
