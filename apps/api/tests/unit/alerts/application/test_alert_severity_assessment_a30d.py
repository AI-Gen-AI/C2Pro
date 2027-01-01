"""JV1-A30d: one severity source for finding-derived alerts.

A risk alert generated from an N4 finding without severity is stored with a
LOW placeholder (the column is NOT NULL). The alert contract must say that the
severity is unassessed (or only AI-proposed) instead of presenting "low".
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest

from src.alerts.application.mappers import AlertMapper
from src.alerts.domain.enums import AlertSeverity, AlertStatus, ApprovalStatus
from src.alerts.domain.models import Alert
from src.alerts.domain.severity_assessment import (
    assess_finding_severity,
    read_severity_assessment,
)
from src.coherence.alert_generator import AlertGenerator


def _risk_alert(item: dict[str, Any]) -> Alert:
    [created] = AlertGenerator(project_id=uuid4()).generate_risk_alerts([item])
    return Alert(
        id=uuid4(),
        project_id=created.project_id,
        severity=AlertSeverity(created.severity.value),
        category=created.category or "risk",
        status=AlertStatus.OPEN,
        approval_status=ApprovalStatus.PENDING,
        rule_id=created.rule_id,
        title=created.title,
        description=created.description,
        alert_type="risk",
        alert_metadata=created.alert_metadata,
        source_clause_id=created.source_clause_id,
    )


@pytest.mark.parametrize(
    ("item", "expected"),
    [
        ({"title": "t", "severity": None}, ("UNASSESSED", None)),
        ({"title": "t"}, ("UNASSESSED", None)),
        ({"title": "t", "severity": "bogus"}, ("UNASSESSED", None)),
        ({"title": "t", "severity": "HIGH"}, ("ASSESSED", None)),
        ({"title": "t", "impact_level": "critical"}, ("ASSESSED", None)),
        ({"title": "t", "severity_proposed": "HIGH"}, ("PROPOSED_UNVALIDATED", "high")),
        # Review precedence: an invalid proposal is not replaced by another field.
        ({"title": "t", "severity_proposed": "SEVERE", "severity": "low"}, ("UNASSESSED", None)),
    ],
)
def test_assess_finding_severity_matches_review_precedence(
    item: dict[str, Any], expected: tuple[str, str | None]
) -> None:
    assert assess_finding_severity(item) == expected


def test_unassessed_n4_finding_keeps_low_placeholder_but_is_reported_unassessed() -> None:
    # N4 bridge output: "severity": None (no verified severity established).
    alert = _risk_alert({"title": "Penalty cap", "description": "d", "severity": None})

    # Storage is unchanged (NOT NULL column, SLA/root-cause rules) ...
    assert alert.severity is AlertSeverity.LOW
    assert alert.alert_metadata["severity_assessment"] == {"status": "UNASSESSED", "proposed": None}

    response = AlertMapper.to_response(alert, uuid4())
    # ... but the contract never presents the placeholder as an assessment.
    assert response.severity_status == "UNASSESSED"
    assert response.severity_proposed is None


def test_proposed_severity_is_exposed_as_unvalidated() -> None:
    alert = _risk_alert({"title": "LD exposure", "description": "d", "severity_proposed": "HIGH"})
    response = AlertMapper.to_response(alert, uuid4())
    assert response.severity_status == "PROPOSED_UNVALIDATED"
    assert response.severity_proposed == "high"


def test_assessed_extractor_severity_is_unchanged() -> None:
    alert = _risk_alert({"title": "Delay", "description": "d", "impact_level": "high"})
    response = AlertMapper.to_response(alert, uuid4())
    assert response.severity == "high"
    assert response.severity_status == "ASSESSED"


def test_historical_risk_alert_without_persisted_assessment_is_derived_from_raw() -> None:
    alert = _risk_alert({"title": "Legacy", "description": "d"})
    alert.alert_metadata = {
        key: value for key, value in alert.alert_metadata.items() if key != "severity_assessment"
    }
    response = AlertMapper.to_response(alert, uuid4())
    assert response.severity == "low"
    assert response.severity_status == "UNASSESSED"


def test_rule_alerts_keep_their_rule_severity_even_with_raw_metadata() -> None:
    # coherence_repository persists rule alerts with {"raw": ...} and a rule_id.
    alert = Alert(
        id=uuid4(),
        project_id=uuid4(),
        severity=AlertSeverity.MEDIUM,
        category="general",
        status=AlertStatus.OPEN,
        approval_status=ApprovalStatus.PENDING,
        rule_id="AUDIT_INCOMPLETE",
        title="Coherence Score withheld",
        description="d",
        alert_metadata={"raw": {"rule_id": "AUDIT_INCOMPLETE"}},
    )
    response = AlertMapper.to_response(alert, uuid4())
    assert response.severity == "medium"
    assert response.severity_status == "ASSESSED"
    assert response.finding_source is None


def test_finding_source_exposes_only_verified_quote_and_located_page() -> None:
    document, revision, clause = uuid4(), uuid4(), uuid4()
    alert = _risk_alert(
        {
            "title": "Penalty",
            "description": "d",
            "clause_ref": "12.3",
            "source_quote": "The Contractor shall pay 0.5% per day",
            "source_quote_status": "VERIFIED",
            "page_number": 7,
            "page_verification_status": "PAGE_LOCATED",
            "source_locator_status": "VERIFIED",
            "source_references": [
                {
                    "document_id": str(document),
                    "revision_id": str(revision),
                    "clause_id": str(clause),
                    "clause_code": "12.3",
                }
            ],
        }
    )
    source = AlertMapper.to_response(alert, uuid4()).finding_source
    assert source is not None
    assert source.review_document_id == str(document)
    assert source.clause_ref == "12.3"
    assert source.quote == "The Contractor shall pay 0.5% per day"
    assert source.page_number == 7


def test_finding_source_withholds_unverified_quote_and_unlocated_page() -> None:
    alert = _risk_alert(
        {
            "title": "Penalty",
            "description": "d",
            "source_quote": "paraphrase",
            "source_quote_status": "NOT_FOUND_IN_DOCUMENT",
            "page_number": 7,
            "page_verification_status": "PAGE_UNVERIFIED_NO_PAGE_MAP",
        }
    )
    source = AlertMapper.to_response(alert, uuid4()).finding_source
    assert source is not None
    assert source.quote is None
    assert source.page_number is None
    assert source.review_document_id is None


@pytest.mark.parametrize(
    "value",
    [None, "x", {"status": "MAYBE"}, {"status": "PROPOSED_UNVALIDATED", "proposed": None}],
)
def test_malformed_persisted_assessment_is_ignored(value: object) -> None:
    assert read_severity_assessment(value) is None
