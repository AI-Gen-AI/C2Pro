from datetime import UTC, date, datetime, timedelta, timezone
from uuid import UUID

import pytest

from src.alerts.domain.enums import AlertSeverity
from src.procurement.domain.package_status_risk import (
    AlertKind,
    ArrivalOrigin,
    PackageStatus,
    PackageStatusEvent,
    PlannedArrival,
    TimingState,
    evaluate_purchase_timing,
    package_status_at,
    summarize_on_time_purchasing,
)

ACTOR = UUID(int=200)
CUTOFF = date(2027, 2, 10)
NEED = date(2027, 2, 18)


def _event(status, effective_day, recorded_day=None):
    effective = date(2027, 2, effective_day)
    return PackageStatusEvent(status, effective, datetime(2027, 2, recorded_day or effective_day, 11, tzinfo=UTC), ACTOR)


def _evaluate(**overrides):
    return evaluate_purchase_timing(**{
        "as_of": CUTOFF, "needed_on_site": NEED, "award_by": date(2027, 2, 9),
        "confirmed_award_limit": True, "history": (), "arrival": None, **overrides,
    })


@pytest.mark.parametrize("status", [PackageStatus.PENDING_OFFERS, PackageStatus.IN_OFFERS])
def test_offer_work_does_not_hide_an_overdue_unawarded_package(status):
    event = _event(status, 4)
    result = _evaluate(history=[_event(PackageStatus.AWARDED, 11), event, _event(PackageStatus.AWARDED, 8, 12)])
    assert result.state == TimingState.NOT_EVALUABLE
    assert result.status_at_cutoff == event
    assert [(alarm.kind, alarm.severity) for alarm in result.alerts] == [(AlertKind.AWARD_OVERDUE, AlertSeverity.CRITICAL)]
    assert _evaluate(history=[event], confirmed_award_limit=False).alerts == ()
    assert _evaluate(history=[event], award_by=CUTOFF).alerts == ()
    assert _evaluate(history=[event], award_by=None).alerts == ()


@pytest.mark.parametrize("status", list(PackageStatus)[2:])
def test_later_states_show_award_occurred_but_do_not_invent_its_date(status):
    event = _event(status, 4)
    result = _evaluate(history=[event])
    assert result.alerts == ()
    assert result.status_at_cutoff is event
    assert package_status_at([event], as_of=date(2027, 2, 1)) is None


@pytest.mark.parametrize("origin", list(ArrivalOrigin))
def test_planned_and_supplier_dates_keep_their_own_source_and_do_not_advance_lifecycle(origin):
    date_after_need = date(2027, 2, 21)
    arrival = PlannedArrival(date_after_need, CUTOFF, origin, "update:1")
    event = _event(PackageStatus.IN_OFFERS, 8)
    result = _evaluate(history=[event], arrival=arrival)
    assert result.state == TimingState.AT_RISK
    assert result.status_at_cutoff is event
    assert result.arrival_origin == origin
    assert result.compared_arrival == date_after_need
    assert tuple(alarm.kind for alarm in result.alerts) == (AlertKind.AWARD_OVERDUE, AlertKind.ARRIVAL_NOT_FEASIBLE)
    assert result.alerts[-1].arrival_origin == origin
    assert result.alerts[-1].severity == AlertSeverity.MEDIUM


def test_stale_future_or_missing_information_cannot_determine_on_time_delivery():
    assert _evaluate().reason == "missing_arrival_evidence"
    assert _evaluate(needed_on_site=None).reason == "missing_required_date"
    arrival = PlannedArrival(date(2027, 2, 8), date(2027, 2, 7), ArrivalOrigin.SUPPLIER_CONFIRMED, "confirmation:4")
    stale = _evaluate(arrival=arrival)
    assert stale.state == TimingState.NOT_EVALUABLE
    assert stale.reason == "arrival_date_passed_without_receipt"
    assert stale.arrival_origin == ArrivalOrigin.SUPPLIER_CONFIRMED
    assert _evaluate(arrival=arrival, as_of=date(2027, 2, 6)).reason == "missing_arrival_evidence"
    with pytest.raises(ValueError, match="requires a source"):
        PlannedArrival(NEED, CUTOFF, ArrivalOrigin.FORECAST, " ")


def test_status_audit_uses_the_project_day_and_requires_valid_event_dates():
    # Las 00:30 en Madrid del 11 son las 23:30 UTC del 10: el corte del 10 no las ve, porque el
    # día del proyecto es el de Madrid, igual que la restricción de la base.
    crossing = datetime(2027, 2, 11, 0, 30, tzinfo=timezone(timedelta(hours=1)))
    event = PackageStatusEvent(PackageStatus.IN_OFFERS, CUTOFF, crossing, ACTOR)
    assert package_status_at([event], as_of=CUTOFF) is None
    assert package_status_at([event], as_of=date(2027, 2, 11)) is event
    inside = PackageStatusEvent(PackageStatus.IN_OFFERS, CUTOFF, datetime(2027, 2, 10, 12, tzinfo=UTC), ACTOR)
    assert package_status_at([inside], as_of=CUTOFF) is inside
    with pytest.raises(ValueError, match="timezone-aware"):
        PackageStatusEvent(PackageStatus.AWARDED, CUTOFF, datetime(2027, 2, 10), ACTOR)
    with pytest.raises(ValueError, match="future event"):
        PackageStatusEvent(PackageStatus.AWARDED, NEED, crossing, ACTOR)


def test_indicator_exposes_denominator_forecasts_and_distinct_actual_lateness():
    unobserved = _evaluate()
    estimated = _evaluate(arrival=PlannedArrival(NEED, CUTOFF, ArrivalOrigin.FORECAST, "estimate:1"))
    arrived = _evaluate(history=[_event(PackageStatus.RECEIVED_ON_SITE, 9)])
    late = _evaluate(history=[_event(PackageStatus.RECEIVED_ON_SITE, 9)], needed_on_site=date(2027, 2, 8))
    risky = _evaluate(arrival=PlannedArrival(date(2027, 2, 20), CUTOFF, ArrivalOrigin.SUPPLIER_CONFIRMED, "confirm:1"))
    assert arrived.reason == "received_on_time"
    assert late.state == TimingState.RECEIVED_LATE
    assert late.reason == "received_late"
    assert late.alerts == ()
    total = summarize_on_time_purchasing([unobserved, estimated, arrived, late, risky])
    assert (total.on_track, total.evaluable, total.not_evaluable) == (2, 4, 1)
    assert (total.at_risk, total.received_late, total.on_track_estimated) == (1, 1, 1)
    assert total.percentage == 50
    assert summarize_on_time_purchasing([unobserved]).percentage is None
