"""Purchase-package lifecycle and ADR-037 D7 cutoff evaluation.

This is a pure domain projection. It neither stores alerts nor changes Salud.
Absence of a dated event, comparable arrival, or approved need date stays visible.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from uuid import UUID
from zoneinfo import ZoneInfo

from src.alerts.domain.contract_deadline import DeadlineThresholds, deadline_severity
from src.alerts.domain.enums import AlertSeverity


# El día del proyecto es el de Madrid, no el de Greenwich: a primera hora UTC va un día por
# detrás, y la restricción de la base ya fecha así.
PROJECT_TIMEZONE = ZoneInfo("Europe/Madrid")


def _project_day(moment: datetime) -> date:
    return moment.astimezone(PROJECT_TIMEZONE).date()


class PackageStatus(StrEnum):
    PENDING_OFFERS = "pending_offers"
    IN_OFFERS = "in_offers"
    AWARDED = "awarded"
    ORDER_ISSUED = "order_issued"
    IN_FABRICATION = "in_fabrication"
    IN_TRANSIT = "in_transit"
    RECEIVED_ON_SITE = "received_on_site"


_ADJUDICATED = frozenset(list(PackageStatus)[2:])


@dataclass(frozen=True, slots=True)
class PackageStatusEvent:
    status: PackageStatus
    effective_on: date
    recorded_at: datetime
    actor_id: UUID

    def __post_init__(self) -> None:
        if self.recorded_at.tzinfo is None or self.recorded_at.utcoffset() is None:
            raise ValueError("package status history requires a timezone-aware recorded timestamp")
        if self.effective_on > _project_day(self.recorded_at):
            raise ValueError("an operational package status cannot be entered as a future event")


def package_status_at(history: Iterable[PackageStatusEvent], *, as_of: date) -> PackageStatusEvent | None:
    """Only recorded events effective at the cutoff qualify; never synthesize prior states."""
    return max(
        (e for e in history if e.effective_on <= as_of and _project_day(e.recorded_at) <= as_of),
        key=lambda e: (e.effective_on, e.recorded_at), default=None,
    )


class ArrivalOrigin(StrEnum):
    FORECAST = "forecast"
    SUPPLIER_CONFIRMED = "supplier_confirmed"


@dataclass(frozen=True, slots=True)
class PlannedArrival:
    arrival_date: date
    recorded_on: date
    origin: ArrivalOrigin
    source_ref: str

    def __post_init__(self) -> None:
        if not self.source_ref.strip():
            raise ValueError("a forecast or supplier date requires a source")


class TimingState(StrEnum):
    ON_TRACK = "on_track"
    AT_RISK = "at_risk"
    RECEIVED_LATE = "received_late"
    NOT_EVALUABLE = "not_evaluable"


class AlertKind(StrEnum):
    AWARD_OVERDUE = "award_overdue"
    ARRIVAL_NOT_FEASIBLE = "arrival_not_feasible"


@dataclass(frozen=True, slots=True)
class PurchaseAlert:
    kind: AlertKind
    severity: AlertSeverity
    deadline: date
    # Forecasts or supplier commitments are comparisons, never physical receipt.
    arrival_origin: ArrivalOrigin | None = None


@dataclass(frozen=True, slots=True)
class PurchaseTimingAssessment:
    state: TimingState
    reason: str
    compared_arrival: date | None
    arrival_origin: ArrivalOrigin | None
    status_at_cutoff: PackageStatusEvent | None
    alerts: tuple[PurchaseAlert, ...]


def _severity(due: date, as_of: date, thresholds: DeadlineThresholds) -> AlertSeverity:
    result = deadline_severity(due, as_of, thresholds)
    assert result is not None  # Unlike generic contract deadlines, the purchase alarm has a known due date.
    return result


def evaluate_purchase_timing(
    *, as_of: date, needed_on_site: date | None, award_by: date | None,
    confirmed_award_limit: bool, history: Iterable[PackageStatusEvent], arrival: PlannedArrival | None,
    thresholds: DeadlineThresholds = DeadlineThresholds(),
) -> PurchaseTimingAssessment:
    state = package_status_at(history, as_of=as_of)
    overdue = (
        (PurchaseAlert(AlertKind.AWARD_OVERDUE, _severity(award_by, as_of, thresholds), award_by),)
        if state and state.status not in _ADJUDICATED and confirmed_award_limit
        and award_by is not None and award_by < as_of
        else ()
    )
    if needed_on_site is None:
        return PurchaseTimingAssessment(TimingState.NOT_EVALUABLE, "missing_required_date", None, None, state, overdue)
    if state and state.status == PackageStatus.RECEIVED_ON_SITE:
        is_late = state.effective_on > needed_on_site
        return PurchaseTimingAssessment(
            TimingState.RECEIVED_LATE if is_late else TimingState.ON_TRACK,
            "received_late" if is_late else "received_on_time",
            state.effective_on, None, state, overdue,
        )
    if arrival is None or arrival.recorded_on > as_of:
        return PurchaseTimingAssessment(TimingState.NOT_EVALUABLE, "missing_arrival_evidence", None, None, state, overdue)
    if arrival.arrival_date < as_of:
        return PurchaseTimingAssessment(
            TimingState.NOT_EVALUABLE, "arrival_date_passed_without_receipt", arrival.arrival_date,
            arrival.origin, state, overdue,
        )
    late = arrival.arrival_date > needed_on_site
    alerts = overdue
    if late:
        alerts = (*alerts, PurchaseAlert(
            AlertKind.ARRIVAL_NOT_FEASIBLE, _severity(needed_on_site, as_of, thresholds),
            needed_on_site, arrival.origin,
        ))
    return PurchaseTimingAssessment(
        TimingState.AT_RISK if late else TimingState.ON_TRACK,
        "arrival_after_need" if late else "arrival_by_need",
        arrival.arrival_date, arrival.origin, state, alerts,
    )


@dataclass(frozen=True, slots=True)
class OnTimePurchasing:
    on_track: int
    at_risk: int
    received_late: int
    not_evaluable: int
    on_track_estimated: int

    @property
    def evaluable(self) -> int:
        return self.on_track + self.at_risk + self.received_late

    @property
    def percentage(self) -> float | None:
        return 100 * self.on_track / self.evaluable if self.evaluable else None


def summarize_on_time_purchasing(assessments: Iterable[PurchaseTimingAssessment]) -> OnTimePurchasing:
    on_track = at_risk = received_late = unknown = estimated = 0
    for result in assessments:
        if result.state == TimingState.ON_TRACK:
            on_track += 1
            estimated += int(result.arrival_origin == ArrivalOrigin.FORECAST)
        elif result.state == TimingState.AT_RISK:
            at_risk += 1
        elif result.state == TimingState.RECEIVED_LATE:
            received_late += 1
        else:
            unknown += 1
    return OnTimePurchasing(on_track, at_risk, received_late, unknown, estimated)
