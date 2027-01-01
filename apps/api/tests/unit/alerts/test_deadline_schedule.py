"""Schedule match and display policies use a deterministic calendar and ordering."""

from datetime import date, timedelta
from uuid import UUID

import pytest

from src.alerts.domain.contract_deadline import DeadlineStatus
from src.alerts.domain.deadline_schedule import (
    ScheduleActivity,
    ScheduleProposal,
    deadline_display_status,
    match_schedule_activity,
    schedule_proposal,
)

DUE = date(2027, 6, 1)


def activity(key, name, offset):
    return ScheduleActivity(
        UUID(int=key), name, DUE + timedelta(days=offset) if offset is not None else None
    )


def test_name_dates_order_and_confidence():
    title = "Inspección eléctrica de la fase 2"
    quote = "La inspección eléctrica de la fase 2 deberá completarse antes de 2027-06-01."
    alternatives = [
        activity(1, "INSPECCION ELECTRICA FASE 2", 1),
        activity(2, "Inspección eléctrica Fase 2", -60),
        activity(3, "Inspección eléctrica Fase 1", 0),
        activity(4, "Entrega de ramales hidráulicos", 0),
    ]
    match = match_schedule_activity(title, quote, DUE, alternatives)
    assert match is not None
    assert match.activity_id == UUID(int=1)
    assert 0.9 < match.confidence < 1
    assert match_schedule_activity(title, quote, DUE, reversed(alternatives)) == match
    assert (
        schedule_proposal(DUE, DUE - timedelta(days=1), match.planned_date)
        == ScheduleProposal.AT_RISK
    )


@pytest.mark.parametrize("other_due", [0, 1, None])
def test_near_ties_and_undated_competitor_are_unvalidated(other_due):
    rows = [activity(1, "Final inspection", 0), activity(2, "Final inspection", other_due)]
    assert match_schedule_activity("Final inspection", "", DUE, rows) is None
    assert match_schedule_activity("Final inspection", "", DUE, reversed(rows)) is None


def test_quote_can_disambiguate_a_generic_title_but_not_invent_relative_dates():
    candidate = activity(1, "Commissioning pumps", 200)
    quote = "The subcontractor shall complete commissioning pumps no later than 2027-06-01."
    match = match_schedule_activity("Technical obligations", quote, DUE, [candidate])
    assert match is not None
    assert match.planned_date > DUE
    assert match_schedule_activity("Technical obligations", quote, None, [candidate]) is None
    assert (
        match_schedule_activity(
            "Technical obligations", "The pumps are referenced", DUE, [candidate]
        )
        is None
    )
    assert (
        match_schedule_activity("Technical obligations", quote, DUE, [activity(5, "Pumps", 0)])
        is None
    )


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (DeadlineStatus.UNCONFIRMED, "validated_by_c2pro"),
        (DeadlineStatus.ON_TRACK, "on_track"),
        (DeadlineStatus.AT_RISK, "at_risk"),
        (DeadlineStatus.COMPLETED, "completed"),
    ],
)
def test_display_precedence(status, expected):
    for as_of in [DUE - timedelta(days=1), DUE]:
        assert schedule_proposal(DUE, as_of, DUE) == ScheduleProposal.VALIDATED
        assert deadline_display_status(DUE, as_of, status, ScheduleProposal.VALIDATED) == expected
    tomorrow = DUE + timedelta(days=1)
    assert schedule_proposal(DUE, tomorrow, DUE) == ScheduleProposal.UNVALIDATED
    assert deadline_display_status(DUE, tomorrow, status, ScheduleProposal.VALIDATED) == (
        "completed" if status is DeadlineStatus.COMPLETED else "vencido_sin_confirmar"
    )
