"""A26p2/A18: exact R7 decisions, withheld states and persisted readback."""
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from src.analysis.domain.trust import artifact_digest
from src.coherence.application import project_exposure as exposure
from src.coherence.models import DashboardSummary
from src.modules.hitl.domain.finding_source_membership import risk_source_item_id
from tests.unit.coherence.test_a26_exposure_score_pure import cfg  # noqa: F401


def test_unknown_and_gaps_are_distinct():
    out = exposure.withheld_exposure([], coverage_gaps=False, approval_pending=False, stale=False)
    assert out.validated is out.projected is None and out.pending_reason == "INSUFFICIENT_EVIDENCE"
    assert tuple(s.dimension for s in out.sub_scores) == exposure.DIMENSIONS
    assert all(s.validated is None and s.projected is None for s in out.sub_scores)
    out = exposure.withheld_exposure(["TIME"], coverage_gaps=True, approval_pending=True, stale=True)
    assert out.validated is None and out.pending_reason == "COVERAGE_GAPS"
    reasons = {s.dimension: s.pending_reason for s in out.sub_scores}
    assert reasons["TIME"] == "EVALUATION_PENDING" and reasons["LEGAL"] == "INSUFFICIENT_EVIDENCE"


def test_exact_signed_review_and_human_override():
    tenant, project, review, artifact, revision = (uuid4() for _ in range(5))
    risk = {"category": "TIME", "severity": "LOW", "source_quote": "Original",
            "source_quote_status": "VERIFIED", "page_verification_status": "PAGE_LOCATED", "page_number": 2}
    before = risk.copy()
    event = {"source_ordinal": 0, "source_item_id": risk_source_item_id(risk), "action": "CONFIRMED",
             "event_id": str(uuid4()), "classification": {"dimension": "LEGAL", "severity": "CRITICAL"}}
    assert exposure.effective_classification(risk, event) == ("LEGAL", "CRITICAL")
    assert exposure.effective_classification(risk, None) == ("TIME", "LOW")
    assert exposure.effective_classification(risk, {"classification": {"dimension": "FAKE"}}) is None
    payload = {"extracted_risks": [risk]}
    row = {"artifact_id": artifact, "artifact_version": 1, "artifact_hash": artifact_digest(payload),
           "document_revision_id": revision, "review_id": review, "payload": payload, "finalized": False,
           "lineage_generation": 1, "lineage_fencing_token": 2, "ledger_revision": 1, "entries": [event]}
    [fact] = exposure.facts_from_review(row, project, tenant)
    assert fact.state == "PENDING" and fact.dimension == "LEGAL"
    dismissed = {**event, "event_id": str(uuid4()), "action": "DISMISSED", "classification": None}
    assert exposure.facts_from_review({**row, "entries": [event, dismissed]}, project, tenant) == []
    row["finalized"] = True
    assert exposure.facts_from_review(row, project, tenant) == []
    receipt = {"project_id": str(project), "review_row_id": str(review), "artifact_id": str(artifact),
               "artifact_version": 1, "artifact_hash": row["artifact_hash"], "generation": 1,
               "fencing_token": 2, "ledger_revision": 1, "signable_as_is": True}
    row["authority"] = {"version": 1, "tenant_id": str(tenant), "project_id": str(project),
                        "review_row_id": str(review), "receipt": receipt}
    [fact] = exposure.facts_from_review(row, project, tenant)
    assert fact.state == "CONFIRMED" and fact.severity == "CRITICAL" and risk == before
    assert exposure.facts_from_review(row, project, uuid4()) == []
    receipt["ledger_revision"] = 0
    assert exposure.facts_from_review(row, project, tenant) == []


@pytest.fixture
def dashboard():
    return DashboardSummary(project_id=str(uuid4()), tenant_id=str(uuid4()), global_score=None, coherence_score=None,
        sub_scores={}, weights_used={}, alert_count=0, document_count=0, last_updated=datetime.now(UTC))


@pytest.mark.asyncio
async def test_flag_and_wire_contract(monkeypatch, dashboard):
    db, project, tenant = AsyncMock(), uuid4(), uuid4()
    monkeypatch.delenv("C2PRO_SCORE_EXPOSURE", raising=False)
    assert await exposure.attach_exposure(dashboard, db, project, tenant) is dashboard
    assert "exposure" not in dashboard.model_dump(mode="json")
    db.execute.assert_not_awaited()
    monkeypatch.setenv("C2PRO_SCORE_EXPOSURE", "1")
    db.execute.return_value = SimpleNamespace(mappings=lambda: SimpleNamespace(all=lambda: []))
    out = await exposure.attach_exposure(dashboard, db, project, tenant)
    assert out.exposure.pending_reason == "INSUFFICIENT_EVIDENCE"
    assert set(out.model_dump(mode="json")["exposure"]) == {"validated", "projected", "sub_scores", "pending_reason"}


@pytest.mark.asyncio
async def test_worker_calculates_dashboard_reads_current_outcome(monkeypatch, cfg, dashboard):
    tenant, project = uuid4(), uuid4()
    fact = exposure.ExposureFact("typed-key", "TIME", "HIGH", "CONFIRMED", "bound-quote")
    inputs = AsyncMock(return_value=([fact], True, False, "basis1", cfg))
    monkeypatch.setattr(exposure, "_inputs", inputs)
    stored = await exposure.prepare_exposure(AsyncMock(), project, tenant)
    expected = exposure.calculate_exposure_score([fact], cfg).global_score
    assert stored["summary"]["validated"] is None and stored["summary"]["projected"] == expected.projected
    assert stored["summary"]["pending_reason"] == "COVERAGE_GAPS"
    monkeypatch.setenv("C2PRO_SCORE_EXPOSURE", "1")
    monkeypatch.setattr(exposure, "calculate_exposure_score", lambda *a: pytest.fail("GET calculated"))
    fresh = await exposure.attach_exposure(dashboard, AsyncMock(), project, tenant, stored=stored, approved=True)
    assert fresh.exposure.model_dump(mode="json") == stored["summary"]
    inputs.return_value = ([fact], False, False, "basis2", cfg)
    stale = await exposure.attach_exposure(dashboard, AsyncMock(), project, tenant, stored=stored, approved=True)
    assert stale.exposure.validated is stale.exposure.projected is None
    assert stale.exposure.pending_reason == "EVALUATION_PENDING"
