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
    assert score.global_score.projected >= score.global_score.validated  # pending only raises the exposure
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
            > calculate_exposure_score(low, cfg).dimensions["BUDGET"].validated)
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


def test_four_critical_in_one_dimension_is_at_least_60():
    revision = uuid4()
    risks = [_risk(i, "EPC-02", "CRITICAL", title=f"t{i}") for i in range(4)]
    facts = b1.b1_facts(tenant=uuid4(), projections=[_projection(revision, risks)], candidates=[], decisions={})
    assert calculate_exposure_score(facts, b1.b1_bands()).dimensions["BUDGET"].validated >= 60


def test_unscored_pending_is_counted_not_dropped():
    tenant, revision = uuid4(), uuid4()
    no_severity = _risk(1, "EPC-07", None)
    scored = _risk(2, "EPC-07", "HIGH")
    dismissed = _risk(3, "EPC-07", None)
    decisions = {alert_id(tenant, revision, risk_hash(dismissed)): {"action": "DISMISSED"}}
    out = b1.b1_inputs(tenant=tenant, projections=[], decisions=decisions,
                       candidates=[(uuid4(), revision, {"extracted_risks": [no_severity, scored, dismissed]})])
    assert out.unscored_pending == 1 and [f.state for f in out.facts] == ["PENDING"]



def test_coverage_incomplete_and_unexamined_pages(monkeypatch):
    monkeypatch.setattr(b1, "global_coverage_status", lambda d: d["status"])
    monkeypatch.setattr(b1, "section_coverage_fields", lambda d: d["rows"])
    gap = {"status": "COMPLETE_WITH_GAPS", "rows": [
        {"status": "NOT_EXAMINED", "page_start": 3, "page_end": 5}, {"status": "EXAMINED", "page_start": 1, "page_end": 2},
        {"status": "NOT_EXAMINED", "page_start": 9, "page_end": 9}]}
    ok = {"status": "COMPLETE", "rows": []}
    unknown = {"status": "UNKNOWN", "rows": []}
    one = lambda d: [(uuid4(), uuid4(), {"n4_review_diagnostics": d})]  # noqa: E731
    assert b1.coverage_of(one(gap)) == (True, 4)
    assert b1.coverage_of(one(unknown)) == (True, None)
    assert b1.coverage_of(one(ok)) == (False, None)
    assert b1.coverage_of([]) == (None, None)


@pytest.mark.asyncio
async def test_exposure_summary_carries_new_fields(monkeypatch):
    monkeypatch.setenv("C2PRO_SELECTIVE_REVIEW", "1")
    monkeypatch.setenv("C2PRO_N4_ENGINE", "review_global_v1")
    revision = uuid4()
    inputs = b1.B1Inputs(
        facts=b1.b1_facts(tenant=uuid4(), projections=[_projection(revision, [_risk(1, "EPC-02")])],
                          candidates=[], decisions={}),
        unscored_pending=3, coverage_incomplete=True, unexamined_pages=7)
    monkeypatch.setattr(b1, "load_b1_inputs", AsyncMock(return_value=inputs))

    class Nested:
        async def __aenter__(self): return None
        async def __aexit__(self, *a): return False

    summary = await exposure._b1_exposure(SimpleNamespace(begin_nested=lambda: Nested()), uuid4(), uuid4())
    dumped = summary.model_dump(mode="json")
    assert (dumped["unscored_pending_count"], dumped["coverage_incomplete"], dumped["unexamined_pages"]) == (3, True, 7)
    assert summary.validated is not None
    only_unscored = b1.B1Inputs(unscored_pending=2)
    monkeypatch.setattr(b1, "load_b1_inputs", AsyncMock(return_value=only_unscored))
    out = await exposure._b1_exposure(SimpleNamespace(begin_nested=lambda: Nested()), uuid4(), uuid4())
    assert out.validated is None and out.unscored_pending_count == 2
    assert "unscored_pending_count" not in exposure.withheld_exposure([], coverage_gaps=False, approval_pending=False, stale=False).model_dump()


@pytest.mark.asyncio
async def test_loader_reads_projection_candidate_and_decisions():
    from src.analysis.domain.trust import TrustState, artifact_digest

    tenant, revision = uuid4(), uuid4()
    confirmed, pending, dismissed = _risk(1, "EPC-02"), _risk(2, "EPC-07"), _risk(3, "EPC-12")
    _, _, projection = _projection(revision, [confirmed])
    candidate = {"extracted_risks": [confirmed, pending, dismissed], KEY: {"kind": "candidate", "schema": "adr034/v1"}}
    projection[KEY].update(kind="trusted_projection")
    rows = [
        SimpleNamespace(trust_state=TrustState.TRUSTED.value, payload=projection, artifact_hash=artifact_digest(projection),
                        document_revision_id=revision, artifact_id=uuid4()),
        SimpleNamespace(trust_state=TrustState.PROPOSED.value, payload=candidate, artifact_hash=artifact_digest(candidate),
                        document_revision_id=revision, artifact_id=uuid4()),
        SimpleNamespace(trust_state=TrustState.PROPOSED.value, payload=candidate, artifact_hash="tampered",
                        document_revision_id=revision, artifact_id=uuid4()),
    ]
    alert = SimpleNamespace(id=alert_id(tenant, revision, risk_hash(dismissed)),
                            alert_metadata={KEY: {"schema": "adr034/v1", "decision": {"action": "DISMISSED"}}})
    answers = iter([SimpleNamespace(all=lambda: rows), SimpleNamespace(all=lambda: [alert])])
    db = SimpleNamespace(scalars=AsyncMock(side_effect=lambda *_: next(answers)))
    out = await b1.load_b1_inputs(db, uuid4(), tenant)
    assert sorted((f.state, f.dimension) for f in out.facts) == [("CONFIRMED", "BUDGET"), ("PENDING", "LEGAL")]
    assert out.unscored_pending == 0
