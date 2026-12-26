"""Rebuild the C4 alert projection from dated, evidenced procurement milestones.

A projection replaces the previous result; it is not an append-only alert log.
Changing a date, status or source never changes an alert's identity. Contract
alert thresholds and Salud are deliberately outside this module.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from uuid import UUID, uuid5

from src.alerts.domain.contract_deadline import DeadlineStatus
from src.alerts.domain.deadline_schedule import (
    DeadlineDisplayStatus,
    ScheduleProposal,
    deadline_display_status,
)
from src.alerts.domain.enums import AlertSeverity
from src.procurement.domain.package_deadlines import DeadlineValue
from src.procurement.domain.package_status_risk import PlannedArrival
from src.procurement.domain.plan_projection import (
    PurchaseBand,
    PurchasePolicy,
    evaluate_purchase_band,
)


class MilestoneKind(StrEnum):
    REQUEST_OFFERS = "request_offers"
    AWARD = "award"
    BUY_BEFORE = "buy_before"
    ARRIVAL = "arrival"


@dataclass(frozen=True, slots=True)
class PackageMilestone:
    package_id: UUID
    kind: MilestoneKind
    title: str
    linked_milestone: str | None
    deadline: DeadlineValue | None
    lead_days: int | None
    critical: bool | None
    manual_status: DeadlineStatus = DeadlineStatus.UNCONFIRMED
    completed_on: date | None = None
    completion_comment: str | None = None
    purchase_evidenced: bool = False
    arrival: PlannedArrival | None = None

    def __post_init__(self) -> None:
        if self.lead_days is not None and self.lead_days < 0:
            raise ValueError("purchase lead time cannot be negative")

    @property
    def id(self) -> UUID:
        return uuid5(self.package_id, f"c2pro/procurement/milestone/{self.kind.value}")


@dataclass(frozen=True, slots=True)
class PackageMilestoneAlert:
    id: UUID
    package_id: UUID
    kind: MilestoneKind
    title: str
    linked_milestone: str | None
    deadline: DeadlineValue | None
    band: PurchaseBand | None
    severity: AlertSeverity | None
    display_status: DeadlineDisplayStatus
    closed: bool
    completed_on: date | None
    completion_comment: str | None
    arrival: PlannedArrival | None

    @property
    def due_date(self) -> date | None:
        return self.deadline.value if self.deadline is not None else None

    @property
    def actionable(self) -> bool:
        return not self.closed and self.severity in (
            AlertSeverity.MEDIUM,
            AlertSeverity.HIGH,
            AlertSeverity.CRITICAL,
        )


_BAND_SEVERITY = {
    PurchaseBand.ON_TIME: AlertSeverity.LOW,
    PurchaseBand.TIGHT: AlertSeverity.HIGH,
    PurchaseBand.LATE: AlertSeverity.CRITICAL,
}


def _evaluate(
    milestone: PackageMilestone,
    *,
    as_of: date,
    policy: PurchasePolicy,
) -> PackageMilestoneAlert:
    deadline = milestone.deadline
    due = deadline.value if deadline and deadline.sources and not deadline.is_estimate else None
    days = (due - as_of).days if due is not None else None
    completed_on = milestone.completed_on
    comment = (milestone.completion_comment or "").strip()
    fulfilled = (
        milestone.manual_status is DeadlineStatus.COMPLETED
        and completed_on is not None
        and completed_on <= as_of
        and bool(comment)
    )
    purchased = milestone.kind is MilestoneKind.BUY_BEFORE and milestone.purchase_evidenced
    closed = fulfilled or purchased
    band = evaluate_purchase_band(
        days,
        lead_days=milestone.lead_days,
        critical=milestone.critical,
        fulfilled=closed,
        policy=policy,
    )
    severity = _BAND_SEVERITY.get(band) if band is not None else None
    status = milestone.manual_status
    if closed:
        status = DeadlineStatus.COMPLETED
    elif status is DeadlineStatus.COMPLETED:
        status = DeadlineStatus.UNCONFIRMED

    # A future arrival is a plan or supplier commitment, not physical receipt. A
    # known mismatch can notify even while the due date is outside the tight band.
    arrival = milestone.arrival if milestone.kind is MilestoneKind.ARRIVAL else None
    if arrival and (arrival.recorded_on > as_of or arrival.arrival_date < as_of or closed):
        arrival = None
    at_risk = arrival is not None and due is not None and arrival.arrival_date > due
    if at_risk and severity in (None, AlertSeverity.LOW):
        severity = AlertSeverity.MEDIUM

    return PackageMilestoneAlert(
        id=milestone.id,
        package_id=milestone.package_id,
        kind=milestone.kind,
        title=milestone.title,
        linked_milestone=milestone.linked_milestone,
        deadline=deadline,
        band=band,
        severity=severity,
        display_status=deadline_display_status(
            due,
            as_of,
            status,
            ScheduleProposal.AT_RISK if at_risk else ScheduleProposal.UNVALIDATED,
        ),
        closed=closed,
        completed_on=completed_on if fulfilled else None,
        completion_comment=comment if fulfilled else None,
        arrival=arrival,
    )


def evaluate_package_milestone_alerts(
    milestones: Iterable[PackageMilestone],
    *,
    as_of: date,
    policy: PurchasePolicy = PurchasePolicy(),
) -> tuple[PackageMilestoneAlert, ...]:
    """Evaluate each limit independently, ignoring exact duplicate input rows.

    Contradictory rows for the same milestone indicate an inconsistent snapshot;
    require the caller to resolve it instead of picking a result by input order.
    """
    unique: dict[tuple[UUID, MilestoneKind], PackageMilestone] = {}
    for milestone in milestones:
        key = (milestone.package_id, milestone.kind)
        if unique.setdefault(key, milestone) != milestone:
            raise ValueError("conflicting versions of a purchase milestone in a single projection")
    return tuple(
        _evaluate(milestone, as_of=as_of, policy=policy) for _, milestone in sorted(unique.items())
    )
