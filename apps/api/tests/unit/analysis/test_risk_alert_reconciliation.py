"""TS-UT-LIVE-ALERTS-001 - decision table of living RISK alerts across revisions (pure)."""

from __future__ import annotations

from uuid import uuid4

from src.analysis.application.risk_alert_reconciliation import (
    PriorAlert,
    RevisionClause,
    finding_identity,
    plan_reconciliation,
)

RETENTION = "A retention of 5% shall be withheld from each payment."
PENALTY = "Delay shall be penalised at 0.1% per day of the contract price."


def _alert(quote: str, status: str = "open", clause: str = "2.3", title: str = "Riesgo") -> PriorAlert:
    raw = {"title": title, "clause_ref": clause, "source_quote": quote}
    return PriorAlert(uuid4(), title, status, "PENDING", raw, {"raw": raw})


def _clauses(*texts: str) -> list[RevisionClause]:
    return [RevisionClause(uuid4(), text) for text in texts]


def _risk(quote: str, clause: str = "2.3", title: str = "Riesgo") -> dict:
    return {"title": title, "clause_ref": clause, "source_quote": quote}


def _outcomes(plan) -> list[str]:
    return [change.outcome for change in plan.changes]


def test_open_alert_with_quote_still_present_is_kept_and_not_duplicated() -> None:
    clauses = _clauses(f"2.3 {RETENTION}  Price changed.")
    plan = plan_reconciliation([_alert(RETENTION)], clauses, [_risk(RETENTION)], to_rev_no=2)
    assert _outcomes(plan) == ["kept"]
    assert plan.changes[0].clause_id == clauses[0].id
    assert plan.create_indexes == []


def test_open_alert_with_quote_gone_is_resolved_and_new_finding_is_created() -> None:
    plan = plan_reconciliation(
        [_alert(RETENTION)], _clauses(PENALTY), [_risk(PENALTY, "5.1", "Penalidad")], to_rev_no=2
    )
    assert _outcomes(plan) == ["resolved"]
    assert "versión 2" in plan.changes[0].reason
    assert plan.create_indexes == [0]


def test_open_alert_survives_even_if_the_extractor_does_not_refind_it() -> None:
    plan = plan_reconciliation([_alert(RETENTION)], _clauses(RETENTION), [], to_rev_no=2)
    assert _outcomes(plan) == ["kept"]


def test_acknowledged_alert_gone_is_resolved() -> None:
    plan = plan_reconciliation([_alert(RETENTION, "acknowledged")], _clauses("otro"), [], to_rev_no=3)
    assert _outcomes(plan) == ["resolved"]


def test_dismissed_alert_unchanged_stays_dismissed() -> None:
    plan = plan_reconciliation([_alert(RETENTION, "dismissed")], _clauses(RETENTION), [_risk(RETENTION)], to_rev_no=2)
    assert _outcomes(plan) == ["dismissed_kept"]
    assert plan.create_indexes == []


def test_dismissed_alert_whose_clause_reappears_changed_is_reopened() -> None:
    changed = "A retention of 10% shall be withheld from each payment."
    plan = plan_reconciliation(
        [_alert(RETENTION, "dismissed")], _clauses(changed), [_risk(changed)], to_rev_no=2
    )
    assert _outcomes(plan) == ["reopened"]
    assert plan.changes[0].matched_risk_index == 0
    assert "Reabierta" in plan.changes[0].reason
    assert plan.create_indexes == []


def test_dismissed_alert_with_clause_removed_only_gets_a_note() -> None:
    plan = plan_reconciliation([_alert(RETENTION, "dismissed")], _clauses("otro"), [], to_rev_no=2)
    assert _outcomes(plan) == ["dismissed_kept"]


def test_quote_matching_ignores_whitespace_and_case() -> None:
    plan = plan_reconciliation([_alert(RETENTION)], _clauses(RETENTION.upper().replace(" ", "\n ")), [], to_rev_no=2)
    assert _outcomes(plan) == ["kept"]


def test_identity_falls_back_to_clause_and_title_without_a_quote() -> None:
    assert finding_identity({"title": "X", "clause_ref": "1"}) == finding_identity({"title": " x ", "clause_ref": "1"})
    assert finding_identity({"title": "X"}) != finding_identity({"title": "Y"})
    assert finding_identity({}) is None
