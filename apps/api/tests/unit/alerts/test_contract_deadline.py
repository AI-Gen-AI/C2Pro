from datetime import date, timedelta

import pytest

from src.alerts.domain.contract_deadline import (
    DeadlineStatus,
    deadline_severity,
    extract_deadline_candidates,
)
from src.alerts.domain.enums import AlertSeverity

AS_OF = date(2027, 3, 1)


@pytest.mark.parametrize(
    ("days", "expected"),
    [
        (31, "low"),
        (30, "medium"),
        (8, "medium"),
        (7, "high"),
        (1, "high"),
        (0, "critical"),
        (-1, "critical"),
    ],
)
def test_threshold_boundaries(days, expected):
    assert deadline_severity(
        AS_OF + timedelta(days=days), AS_OF, DeadlineStatus.UNCONFIRMED
    ) == AlertSeverity(expected)


@pytest.mark.parametrize(
    ("status", "days", "expected"),
    [
        (DeadlineStatus.ON_TRACK, 8, AlertSeverity.LOW),
        (DeadlineStatus.ON_TRACK, 7, AlertSeverity.MEDIUM),
        (DeadlineStatus.ON_TRACK, 0, AlertSeverity.CRITICAL),
        (DeadlineStatus.AT_RISK, -1, AlertSeverity.CRITICAL),
        (DeadlineStatus.COMPLETED, -1, None),
    ],
)
def test_status_rules(status, days, expected):
    assert deadline_severity(AS_OF + timedelta(days=days), AS_OF, status) == expected


@pytest.mark.parametrize(
    "clause",
    [
        "Entrega a más tardar el 14 de marzo de 2027.",
        "Delivery due March 14, 2027.",
        "Delivery due 14 March 2027.",
        "Delivery due 2027-03-14.",
    ],
)
def test_bilingual_explicit_date(clause):
    (candidate,) = extract_deadline_candidates(clause)
    assert candidate.due == date(2027, 3, 14)
    assert clause[candidate.start : candidate.end] == candidate.quote


@pytest.mark.parametrize(
    ("declaration", "expected"),
    [
        ("The Contractor shall achieve Completion by 30 June 2027", date(2027, 6, 30)),
        ("The contractual completion date is June 30, 2027.", date(2027, 6, 30)),
        ("Date of Completion: June 30, 2027.", date(2027, 6, 30)),
        ("Fecha de finalización: 30/06/2027", date(2027, 6, 30)),
        ("La fecha contractual de finalización se fija en el 03/04/2027.", date(2027, 4, 3)),
        ("Fecha de finalización contractual: 30 de junio de 2027.", date(2027, 6, 30)),
    ],
)
def test_contractual_completion_declaration(declaration, expected):
    source = f"Introducción.  {declaration}  \n"
    (candidate,) = extract_deadline_candidates(source)
    assert candidate.due == expected
    assert candidate.unresolved_reason is None
    assert source[candidate.start : candidate.end] == candidate.quote == declaration


@pytest.mark.parametrize(
    "clause",
    [
        "Estimated completion date: June 30, 2027.",
        "Actual completion date: June 30, 2027.",
        "The completion date is not June 30, 2027.",
        "The completion date is documented in the report of June 30, 2027.",
        "The completion date is 03/04/2027.",
        "Reunión de seguimiento: 30/06/2027.",
        "Fecha de finalización: pendiente del informe de entrega del 30/06/2027.",
    ],
)
def test_completion_mentions_or_unlocalized_dates_do_not_create_deadlines(clause):
    assert extract_deadline_candidates(clause) == ()


@pytest.mark.parametrize(
    ("clause", "reason"),
    [
        ("Fecha de finalización: 31/06/2027.", "invalid_calendar_date"),
        ("Fecha de finalización: 30/06/2027 o 01/07/2027.", "ambiguous_multiple_dates"),
        ("Fecha de finalización: 30 días desde el acta.", "relative_to_event"),
    ],
)
def test_completion_date_does_not_guess(clause, reason):
    (candidate,) = extract_deadline_candidates(clause)
    assert candidate.due is None
    assert candidate.unresolved_reason == reason


@pytest.mark.parametrize(
    "clause",
    [
        "El plazo será de 30 días desde el acta.",
        "Delivery due 30 days after commencement.",
    ],
)
def test_relative_deadline_is_not_inferred(clause):
    (candidate,) = extract_deadline_candidates(clause)
    assert candidate.due is None
    assert candidate.unresolved_reason == "relative_to_event"


def test_override_gate(monkeypatch):
    from src.core.tasks.deadline_alerts import resolve_as_of

    monkeypatch.delenv("C2PRO_ALLOW_AS_OF_OVERRIDE", raising=False)
    with pytest.raises(ValueError, match="override disabled"):
        resolve_as_of("2027-01-01")
    monkeypatch.setenv("C2PRO_ALLOW_AS_OF_OVERRIDE", "1")
    assert resolve_as_of("2027-01-01") == date(2027, 1, 1)


def test_status_comments():
    from pydantic import ValidationError

    from src.alerts.adapters.http.deadline_router import DeadlineStatusPatch

    for status in ("at_risk", "completed"):
        with pytest.raises(ValidationError):
            DeadlineStatusPatch(status=status, comment=" ")
        assert DeadlineStatusPatch(status=status, comment=" Acta ").comment == "Acta"
    assert DeadlineStatusPatch(status="on_track").comment is None
