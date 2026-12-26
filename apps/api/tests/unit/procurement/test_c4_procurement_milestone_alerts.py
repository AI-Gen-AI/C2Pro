"""C4 acceptance after #1497: no fixed contractual bands and no expected failures."""

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from uuid import UUID

import pytest

from src.alerts.domain.contract_deadline import DeadlineStatus, deadline_severity
from src.alerts.domain.deadline_schedule import DeadlineDisplayStatus
from src.alerts.domain.enums import AlertSeverity
from src.health.application.b10_scoring import score_b10
from src.health.domain.b10 import B10Inputs
from src.procurement.domain.package_deadlines import (
    DeadlineValue,
    ProcurementTimingOrigin,
    TimingEvidence,
)
from src.procurement.domain.package_milestone_alerts import (
    MilestoneKind,
    PackageMilestone,
    evaluate_package_milestone_alerts,
)
from src.procurement.domain.package_status_risk import ArrivalOrigin, PlannedArrival
from src.procurement.domain.plan_projection import PurchaseBand, PurchasePolicy

AS_OF = date(2027, 2, 10)
PACKAGE_ID = UUID(int=500)
EVIDENCE = TimingEvidence(ProcurementTimingOrigin.USER_CONFIRMED, "Ficha sintética de bombas")


def _limit(days: int) -> DeadlineValue:
    return DeadlineValue(AS_OF + timedelta(days=days), (EVIDENCE,))


def _milestone(kind: MilestoneKind = MilestoneKind.BUY_BEFORE, days: int = 2) -> PackageMilestone:
    return PackageMilestone(
        PACKAGE_ID,
        kind,
        "Suministro de bombas",
        "Montaje de bombas",
        _limit(days),
        20,
        False,
    )


def _evaluate(*items: PackageMilestone, policy: PurchasePolicy = PurchasePolicy()):
    return evaluate_package_milestone_alerts(items, as_of=AS_OF, policy=policy)


def test_each_milestone_alert_uses_its_own_due_limit() -> None:
    items = tuple(
        _milestone(kind, days)
        for kind, days in (
            (MilestoneKind.REQUEST_OFFERS, 31),
            (MilestoneKind.AWARD, 5),
            (MilestoneKind.BUY_BEFORE, 4),
            (MilestoneKind.ARRIVAL, -1),
        )
    )
    by_kind = {alert.kind: alert for alert in _evaluate(*items)}

    assert len(by_kind) == len(items)
    for milestone, severity, actionable in zip(
        items,
        (AlertSeverity.LOW, AlertSeverity.LOW, AlertSeverity.HIGH, AlertSeverity.CRITICAL),
        (False, False, True, True),
        strict=True,
    ):
        alert = by_kind[milestone.kind]
        assert alert.deadline == milestone.deadline
        assert alert.id == milestone.id
        assert alert.linked_milestone == milestone.linked_milestone
        assert alert.severity is severity
        assert alert.actionable is actionable


@pytest.mark.parametrize(
    ("days", "lead", "critical", "policy", "band", "severity"),
    [
        (5, 20, False, PurchasePolicy(), PurchaseBand.ON_TIME, AlertSeverity.LOW),
        (4, 20, False, PurchasePolicy(), PurchaseBand.TIGHT, AlertSeverity.HIGH),
        (5, 21, False, PurchasePolicy(), PurchaseBand.TIGHT, AlertSeverity.HIGH),
        (10, 20, True, PurchasePolicy(), PurchaseBand.ON_TIME, AlertSeverity.LOW),
        (9, 20, True, PurchasePolicy(), PurchaseBand.TIGHT, AlertSeverity.HIGH),
        (3, 2, True, PurchasePolicy(), PurchaseBand.ON_TIME, AlertSeverity.LOW),
        (2, 2, False, PurchasePolicy(), PurchaseBand.TIGHT, AlertSeverity.HIGH),
        (0, 2, False, PurchasePolicy(), PurchaseBand.TIGHT, AlertSeverity.HIGH),
        (-1, 2, False, PurchasePolicy(), PurchaseBand.LATE, AlertSeverity.CRITICAL),
        (6, 20, False, PurchasePolicy(30, 60, 4), PurchaseBand.ON_TIME, AlertSeverity.LOW),
        (5, 20, False, PurchasePolicy(30, 60, 4), PurchaseBand.TIGHT, AlertSeverity.HIGH),
        (11, 20, True, PurchasePolicy(30, 60, 4), PurchaseBand.TIGHT, AlertSeverity.HIGH),
        (3, 2, False, PurchasePolicy(30, 60, 4), PurchaseBand.TIGHT, AlertSeverity.HIGH),
        (5, None, False, PurchasePolicy(), None, None),
        (5, 20, None, PurchasePolicy(), None, None),
        (-1, None, None, PurchasePolicy(), PurchaseBand.LATE, AlertSeverity.CRITICAL),
    ],
)
def test_proportional_boundaries_and_overdue(days, lead, critical, policy, band, severity) -> None:
    (alert,) = _evaluate(
        replace(_milestone(days=days), lead_days=lead, critical=critical), policy=policy
    )
    assert alert.band is band
    assert alert.severity is severity
    assert not alert.closed
    assert (alert.display_status is DeadlineDisplayStatus.OVERDUE) is (days < 0)


@pytest.mark.parametrize(
    "deadline",
    [
        None,
        DeadlineValue(AS_OF - timedelta(days=1), ()),
        DeadlineValue(
            AS_OF - timedelta(days=1),
            (TimingEvidence(ProcurementTimingOrigin.C2PRO_ESTIMATE, "estimación"),),
        ),
    ],
)
def test_missing_or_estimated_limits_are_not_confirmed_late_or_on_time(deadline) -> None:
    (alert,) = _evaluate(replace(_milestone(), deadline=deadline))
    assert alert.band is None
    assert alert.severity is None
    assert not alert.actionable
    assert alert.display_status is DeadlineDisplayStatus.UNVALIDATED
    assert alert.deadline == deadline


def test_documented_completion_closes_only_its_alert() -> None:
    fulfilled = replace(
        _milestone(MilestoneKind.AWARD),
        manual_status=DeadlineStatus.COMPLETED,
        completed_on=AS_OF - timedelta(days=1),
        completion_comment=" Acta de Compras. ",
    )
    by_kind = {
        alert.kind: alert for alert in _evaluate(fulfilled, _milestone(MilestoneKind.ARRIVAL, -1))
    }
    completed = by_kind[MilestoneKind.AWARD]
    assert completed.closed and not completed.actionable
    assert completed.display_status is DeadlineDisplayStatus.COMPLETED
    assert completed.completed_on == AS_OF - timedelta(days=1)
    assert completed.completion_comment == "Acta de Compras."
    assert by_kind[MilestoneKind.ARRIVAL].display_status is DeadlineDisplayStatus.OVERDUE
    assert not by_kind[MilestoneKind.ARRIVAL].closed


@pytest.mark.parametrize(
    ("completed_on", "comment"),
    [(AS_OF, " "), (None, "Acta"), (AS_OF + timedelta(days=1), "Acta"), (AS_OF, None)],
)
def test_manual_completion_requires_actual_date_and_comment(completed_on, comment) -> None:
    (alert,) = _evaluate(
        replace(
            _milestone(days=-1),
            manual_status=DeadlineStatus.COMPLETED,
            completed_on=completed_on,
            completion_comment=comment,
        )
    )
    assert not alert.closed
    assert alert.display_status is DeadlineDisplayStatus.OVERDUE
    assert alert.completed_on is None and alert.completion_comment is None


def test_purchase_evidence_closes_launch_but_not_arrival() -> None:
    launch, arrival = (
        replace(_milestone(kind, -1), purchase_evidenced=True)
        for kind in (MilestoneKind.BUY_BEFORE, MilestoneKind.ARRIVAL)
    )
    by_kind = {alert.kind: alert for alert in _evaluate(launch, arrival)}
    assert by_kind[MilestoneKind.BUY_BEFORE].closed
    assert by_kind[MilestoneKind.BUY_BEFORE].band is None
    assert by_kind[MilestoneKind.ARRIVAL].actionable


def test_recalculation_reuses_identity_and_rejects_conflicting_duplicates() -> None:
    launch = _milestone(days=-1)
    arrival = _milestone(MilestoneKind.ARRIVAL, 8)
    another_package = replace(launch, package_id=UUID(int=501))
    before = _evaluate(launch, arrival, another_package)
    assert len({alert.id for alert in before}) == 3
    assert _evaluate(another_package, launch, arrival, launch) == before

    revised = replace(launch, deadline=_limit(8), linked_milestone="Actividad reprogramada")
    after = _evaluate(revised, revised, arrival)
    by_id = {alert.id: alert for alert in after}
    assert set(by_id) == {launch.id, arrival.id}
    assert by_id[launch.id].severity is AlertSeverity.LOW
    assert by_id[launch.id].due_date == AS_OF + timedelta(days=8)
    assert by_id[launch.id].linked_milestone == "Actividad reprogramada"
    with pytest.raises(ValueError, match="conflicting versions"):
        _evaluate(launch, revised)


def test_manual_forecast_never_lowers_calendar_severity() -> None:
    late = replace(_milestone(days=-4), manual_status=DeadlineStatus.ON_TRACK)
    tight = replace(_milestone(MilestoneKind.ARRIVAL, 4), manual_status=DeadlineStatus.ON_TRACK)
    by_kind = {alert.kind: alert for alert in _evaluate(late, tight)}
    assert by_kind[MilestoneKind.BUY_BEFORE].severity is AlertSeverity.CRITICAL
    assert by_kind[MilestoneKind.BUY_BEFORE].display_status is DeadlineDisplayStatus.OVERDUE
    assert by_kind[MilestoneKind.ARRIVAL].severity is AlertSeverity.HIGH
    assert by_kind[MilestoneKind.ARRIVAL].display_status is DeadlineDisplayStatus.ON_TRACK


@pytest.mark.parametrize("origin", list(ArrivalOrigin))
def test_arrival_after_due_notifies_without_a_false_receipt_and_keeps_source(origin) -> None:
    arrival = PlannedArrival(
        AS_OF + timedelta(days=15), AS_OF, origin, "Aviso de proveedor sintético"
    )
    (alert,) = _evaluate(replace(_milestone(MilestoneKind.ARRIVAL, 12), arrival=arrival))
    assert alert.band is PurchaseBand.ON_TIME
    assert alert.severity is AlertSeverity.MEDIUM
    assert alert.actionable and not alert.closed
    assert alert.due_date == AS_OF + timedelta(days=12)
    assert alert.arrival == arrival
    assert alert.display_status is DeadlineDisplayStatus.SCHEDULE_RISK


def test_arrival_forecast_does_not_override_a_more_urgent_level_or_forecast_at_cutoff() -> None:
    base = _milestone(MilestoneKind.ARRIVAL, -1)
    planned = PlannedArrival(
        AS_OF + timedelta(days=5), AS_OF, ArrivalOrigin.FORECAST, "Estimación sintética"
    )
    (overdue,) = _evaluate(replace(base, arrival=planned))
    assert overdue.arrival is planned and overdue.severity is AlertSeverity.CRITICAL
    assert overdue.display_status is DeadlineDisplayStatus.OVERDUE
    (future,) = _evaluate(
        replace(base, arrival=replace(planned, recorded_on=AS_OF + timedelta(days=1)))
    )
    (stale,) = _evaluate(
        replace(base, arrival=replace(planned, arrival_date=AS_OF - timedelta(days=2)))
    )
    assert future.arrival is None and stale.arrival is None


def test_procurement_evaluation_does_not_change_health_or_contract_deadline_bands() -> None:
    cutoff = datetime(2027, 2, 10, 12, 0, tzinfo=UTC)
    before = score_b10(B10Inputs(), cutoff=cutoff)
    (procurement,) = _evaluate(_milestone(days=0))
    assert procurement.severity is AlertSeverity.HIGH
    for days, expected in [
        (0, AlertSeverity.CRITICAL),
        (7, AlertSeverity.HIGH),
        (30, AlertSeverity.MEDIUM),
    ]:
        assert deadline_severity(AS_OF + timedelta(days=days), AS_OF) is expected
    assert score_b10(B10Inputs(), cutoff=cutoff) == before


def test_negative_lead_is_rejected() -> None:
    with pytest.raises(ValueError, match="cannot be negative"):
        replace(_milestone(), lead_days=-1)
