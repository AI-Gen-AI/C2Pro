"""JV1 B1 contract-only exposure: synthetic findings only, no database, no private data."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from src.analysis.domain.selective_review import KEY, alert_id, risk_hash
from src.coherence import router as coherence_router
from src.coherence.application import b1_exposure as b1
from src.coherence.application import project_exposure as exposure
from src.coherence.application.validated_findings_evidence import calculate_exposure_score

pytestmark = pytest.mark.unit

EXPECTED = {
    "BUDGET": {"EPC-01", "EPC-02", "EPC-03", "EPC-19"},
    "TIME": {"EPC-04", "EPC-05"},
    "TECHNICAL": {"EPC-06"},
    "QUALITY": {"EPC-14", "EPC-15"},
    "LEGAL": {"EPC-07", "EPC-08", "EPC-09", "EPC-10", "EPC-11", "EPC-16", "EPC-17", "EPC-18"},
    "SCOPE": {"EPC-12", "EPC-13", "EPC-20"},
}


def _risk(n: int, control: str | None, severity: str = "HIGH", **extra):
    return {"title": f"Synthetic {n}", "description": "d", "category": "general", "severity_proposed": severity,
            "finding_type": "RIESGO", "epc_control_id": control, **extra}


def _projection(revision, risks):
    entries = [{"finding_hash": risk_hash(r), "action": "CONFIRMED", "actor": "system:c2pro-auto-accept"} for r in risks]
    confirmed = [{**r, "severity": r["severity_proposed"]} for r in risks]
    return uuid4(), revision, {"extracted_risks": confirmed, KEY: {"kind": "trusted_projection", "schema": "adr034/v1",
                                                                  "confirmations": entries}}


def test_mapping_table_is_explicit_and_complete():
    table = {c: d for d, controls in EXPECTED.items() for c in controls}
    assert dict(b1.EPC_DIMENSION) == table
    assert len(table) == 20


def test_validated_from_projection_pending_from_candidate_dismissed_never_counts():
    tenant, revision = uuid4(), uuid4()
    confirmed = [_risk(1, "EPC-02"), _risk(2, "EPC-05", "MEDIUM")]
    pending, dismissed, notice = _risk(3, "EPC-07", "CRITICAL"), _risk(4, "EPC-12"), {
        **_risk(5, None), "finding_type": "COBERTURA", "category": "LEGAL"}
    candidate = (uuid4(), revision, {"extracted_risks": [*confirmed, pending, dismissed, notice]})
    decisions = {alert_id(tenant, revision, risk_hash(dismissed)): {"action": "DISMISSED"}}
    facts = b1.b1_facts(tenant=tenant, projections=[_projection(revision, confirmed)],
                        candidates=[candidate], decisions=decisions)
    by_state = {s: sorted(f.dimension for f in facts if f.state == s) for s in ("CONFIRMED", "PENDING")}
    assert by_state == {"CONFIRMED": ["BUDGET", "TIME"], "PENDING": ["LEGAL"]}
    assert len(facts) == 3  # the coverage notice and the dismissed finding never count
    score = calculate_exposure_score(facts, b1.b1_bands())
    assert score.validated_fact_count == 2 and score.pending_fact_count == 1
    assert score.global_score.validated is not None
    assert score.global_score.projected < score.global_score.validated  # pending only lowers the projection
    legal = score.dimensions["LEGAL"]
    assert legal.validated is None and legal.projected is not None
    assert score.dimensions["SCOPE"].validated is None and score.dimensions["SCOPE"].projected is None


def test_severity_weights_and_unknown_dimension():
    tenant, revision = uuid4(), uuid4()
    low = b1.b1_facts(tenant=tenant, projections=[_projection(revision, [_risk(1, "EPC-01", "LOW")])],
                      candidates=[], decisions={})
    crit = b1.b1_facts(tenant=tenant, projections=[_projection(revision, [_risk(1, "EPC-01", "CRITICAL")])],
                       candidates=[], decisions={})
    cfg = b1.b1_bands()
    assert (calculate_exposure_score(crit, cfg).dimensions["BUDGET"].validated
            < calculate_exposure_score(low, cfg).dimensions["BUDGET"].validated)
    summary = exposure.withheld_exposure(["BUDGET"], coverage_gaps=False, approval_pending=False, stale=False,
                                         scored=calculate_exposure_score(low, cfg))
    reasons = {s.dimension.value: s.pending_reason for s in summary.sub_scores}
    assert reasons["BUDGET"] is None and reasons["TIME"] == "INSUFFICIENT_EVIDENCE"
    assert summary.validated is not None and summary.pending_reason is None


def test_category_fallback_without_control_and_unmappable_skipped():
    assert b1.dimension_of({"epc_control_id": None, "category": "SCHEDULE"}) == "TIME"
    assert b1.dimension_of({"epc_control_id": "EPC-99", "category": "general"}) is None


def test_malformed_projection_grants_nothing():
    revision = uuid4()
    artifact, rev, payload = _projection(revision, [_risk(1, "EPC-01")])
    payload["extracted_risks"] = []
    assert b1.b1_facts(tenant=uuid4(), projections=[(artifact, rev, payload)], candidates=[], decisions={}) == []


@pytest.mark.asyncio
async def test_triad_gate_returns_null_coherence(monkeypatch):
    monkeypatch.setenv("C2PRO_SELECTIVE_REVIEW", "1")
    monkeypatch.setenv("C2PRO_N4_ENGINE", "review_global_v1")

    def db(types):
        result = SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: types))
        return SimpleNamespace(execute=AsyncMock(return_value=result))

    assert await coherence_router._b1_triad_incomplete(db(["contract"]), uuid4()) is True
    assert await coherence_router._b1_triad_incomplete(db(["contract", "budget", "schedule"]), uuid4()) is False
    monkeypatch.delenv("C2PRO_SELECTIVE_REVIEW")
    assert await coherence_router._b1_triad_incomplete(db(["contract"]), uuid4()) is False
