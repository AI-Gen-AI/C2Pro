"""A26p2/A18: withheld contract and exact human classification."""
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from src.coherence.application import project_exposure as exposure


def test_six_dimensions_and_null_not_zero():
    out = exposure.withheld_exposure([], coverage_gaps=False, approval_pending=False, stale=False)
    assert out.validated is out.projected is None
    assert out.pending_reason == "INSUFFICIENT_EVIDENCE"
    assert tuple(s.dimension for s in out.sub_scores) == exposure.DIMENSIONS
    assert all(s.validated is None and s.projected is None for s in out.sub_scores)


def test_gaps_precede_pending_and_do_not_invent_dimension_attribution():
    out = exposure.withheld_exposure(["TIME"], coverage_gaps=True, approval_pending=True, stale=True)
    assert out.pending_reason == "COVERAGE_GAPS"
    assert out.validated is None
    assert {s.dimension: s.pending_reason for s in out.sub_scores}["TIME"] == "EVALUATION_PENDING"
    assert {s.dimension: s.pending_reason for s in out.sub_scores}["LEGAL"] == "INSUFFICIENT_EVIDENCE"


def test_human_override_uses_latest_typed_event_without_mutating_risk():
    risk = {"category": "TIME", "severity": "LOW", "source_quote": "Original", "source_quote_status": "VERIFIED"}
    event = {"action": "CONFIRMED", "classification": {"dimension": "LEGAL", "severity": "CRITICAL"}}
    classification = exposure.effective_classification(risk, event)
    assert classification == ("LEGAL", "CRITICAL")
    assert risk == {"category": "TIME", "severity": "LOW", "source_quote": "Original", "source_quote_status": "VERIFIED"}
    assert exposure.effective_classification(risk, None) == ("TIME", "LOW")
    assert exposure.effective_classification(risk, {"classification": {"dimension": "FAKE"}}) is None


@pytest.mark.asyncio
async def test_flag_off_has_no_queries_or_added_member(monkeypatch):
    monkeypatch.delenv("C2PRO_SCORE_EXPOSURE", raising=False)
    db = AsyncMock()
    summary = SimpleNamespace()
    assert await exposure.attach_exposure(summary, db, uuid4(), uuid4()) is summary
    db.execute.assert_not_awaited()


@pytest.mark.asyncio
async def test_flag_on_empty_evidence_is_unknown(monkeypatch):
    monkeypatch.setenv("C2PRO_SCORE_EXPOSURE", "1")
    db = AsyncMock()
    db.execute.return_value = SimpleNamespace(mappings=lambda: SimpleNamespace(all=lambda: []))
    summary = SimpleNamespace(score_reason=None, model_copy=lambda *, update: update)
    out = await exposure.attach_exposure(summary, db, uuid4(), uuid4())
    assert out["exposure"].pending_reason == "INSUFFICIENT_EVIDENCE"


def test_exact_signed_review_only_promotes_the_current_decision():
    from src.analysis.domain.trust import artifact_digest
    from src.modules.hitl.domain.finding_source_membership import risk_source_item_id

    tenant, project, review, artifact, revision = (uuid4() for _ in range(5))
    risk = {
        "category": "TIME", "severity": "LOW", "source_quote": "Original",
        "source_quote_status": "VERIFIED", "page_verification_status": "PAGE_LOCATED", "page_number": 2,
    }
    payload = {"extracted_risks": [risk]}
    event = {"source_ordinal": 0, "source_item_id": risk_source_item_id(risk),
             "action": "CONFIRMED", "event_id": str(uuid4()),
             "classification": {"dimension": "LEGAL", "severity": "HIGH"}}
    row = {
        "artifact_id": artifact, "artifact_version": 1, "artifact_hash": artifact_digest(payload),
        "document_revision_id": revision, "review_id": review, "payload": payload,
        "finalized": False, "lineage_generation": 1, "lineage_fencing_token": 2,
        "ledger_revision": 1, "entries": [event],
    }
    facts = exposure.facts_from_review(row, project, tenant)
    assert len(facts) == 1 and facts[0].state == "PENDING" and facts[0].dimension == "LEGAL"
    row["finalized"] = True
    assert exposure.facts_from_review(row, project, tenant) == []
    receipt = {"project_id": str(project), "review_row_id": str(review), "artifact_id": str(artifact),
               "artifact_version": 1, "artifact_hash": row["artifact_hash"], "generation": 1,
               "fencing_token": 2, "ledger_revision": 1, "signable_as_is": True}
    row["authority"] = {"version": 1, "tenant_id": str(tenant), "project_id": str(project),
                        "review_row_id": str(review), "receipt": receipt}
    facts = exposure.facts_from_review(row, project, tenant)
    assert len(facts) == 1 and facts[0].state == "CONFIRMED" and facts[0].severity == "HIGH"
    assert exposure.facts_from_review(row, project, uuid4()) == []
    receipt["ledger_revision"] = 0
    assert exposure.facts_from_review(row, project, tenant) == []


def test_serialization_omits_disabled_exposure():
    from datetime import UTC, datetime

    from src.coherence.models import DashboardSummary

    summary = DashboardSummary(
        project_id=str(uuid4()), tenant_id=str(uuid4()), global_score=None, coherence_score=None,
        sub_scores={}, weights_used={}, alert_count=0, document_count=0, last_updated=datetime.now(UTC),
    )
    assert "exposure" not in summary.model_dump(mode="json")
    on = summary.model_copy(update={"exposure": exposure.withheld_exposure(
        [], coverage_gaps=False, approval_pending=False, stale=False,
    )})
    assert set(on.model_dump(mode="json")["exposure"]) == {"validated", "projected", "sub_scores", "pending_reason"}
