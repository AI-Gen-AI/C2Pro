"""C4 procurement milestone alerts (ADR-037 D7).

Each milestone is judged by its own window, never by the contractual day bands of Phase 1:
a long lead time is not "medium" because thirty days are left, but because its own window
says so.

Closed by Dirección on 27/12: «Justo» is HIGH, «Tarde» is CRITICAL, «Sin evidencia» is
MEDIUM and carries the reason, and «A tiempo» and «Comprado» raise no alert at all.

Bands: for a package that is not purchased and whose «comprar antes de» limit has not
passed, the remaining days are strictly smaller than ``max(min_days, pct x lead_time)``.
Equality with the window is on time. The day of the limit is still «Justo»; «Tarde» starts
the day after.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum
from uuid import UUID

from src.alerts.domain.contract_deadline import DeadlineStatus
from src.alerts.domain.deadline_schedule import DeadlineDisplayStatus
from src.alerts.domain.enums import AlertSeverity

MISSING_LEAD_TIME = "sin plazo acreditado para el hito"
MISSING_PURCHASE_STATE = "sin estado de compra del paquete"


class MilestoneBand(StrEnum):
    ON_TIME = "on_time"
    FAIR = "fair"
    LATE = "late"
    NO_EVIDENCE = "no_evidence"
    CLOSED = "closed"


@dataclass(frozen=True, slots=True)
class ProcurementBandConfig:
    """Proportional bands of one project; 25 % and 50 % with three days by default."""

    fair_pct: Decimal = Decimal(25)
    critical_fair_pct: Decimal = Decimal(50)
    min_days: int = 3

    def __post_init__(self) -> None:
        for value in (self.fair_pct, self.critical_fair_pct):
            if not isinstance(value, Decimal) or not value.is_finite() or value <= 0:
                raise ValueError("band percentages require a positive finite Decimal")
        if type(self.min_days) is not int or self.min_days < 0:
            raise ValueError("min_days requires a nonnegative integer")

    def window_days(self, lead_time_days: int, *, critical: bool) -> Decimal:
        pct = self.critical_fair_pct if critical else self.fair_pct
        return max(Decimal(self.min_days), pct * Decimal(lead_time_days) / Decimal(100))


@dataclass(frozen=True, slots=True)
class PackageMilestone:
    """One milestone of a package, with the evidence the plan actually holds."""

    id: UUID
    package_id: UUID
    kind: str
    title: str
    due_date: date
    linked_milestone: str | None = None
    lead_time_days: int | None = None
    purchased: bool | None = None
    purchased_on: date | None = None
    manual_status: DeadlineStatus | None = None
    completed_on: date | None = None
    completion_comment: str | None = None

    def __post_init__(self) -> None:
        if not self.title.strip():
            raise ValueError("a milestone requires a title")
        if self.lead_time_days is not None and (
            type(self.lead_time_days) is not int or self.lead_time_days < 0
        ):
            raise ValueError("lead_time_days requires a nonnegative integer")


@dataclass(frozen=True, slots=True)
class PackageMilestoneAlert:
    """One alert; its identity is the milestone, so recalculating never duplicates it."""

    id: UUID
    package_id: UUID
    title: str
    due_date: date
    linked_milestone: str | None
    severity: AlertSeverity
    display_status: DeadlineDisplayStatus
    band: MilestoneBand
    closed: bool = False
    missing_evidence_reason: str | None = None
    completed_on: date | None = None
    completion_comment: str | None = None


def _evaluate_one(
    milestone: PackageMilestone,
    *,
    as_of: date,
    config: ProcurementBandConfig,
    critical: bool,
) -> PackageMilestoneAlert | None:
    def alert(
        *,
        severity: AlertSeverity,
        display_status: DeadlineDisplayStatus,
        band: MilestoneBand,
        closed: bool = False,
        missing_evidence_reason: str | None = None,
    ) -> PackageMilestoneAlert:
        return PackageMilestoneAlert(
            id=milestone.id,
            package_id=milestone.package_id,
            title=milestone.title,
            due_date=milestone.due_date,
            linked_milestone=milestone.linked_milestone,
            severity=severity,
            display_status=display_status,
            band=band,
            closed=closed,
            missing_evidence_reason=missing_evidence_reason,
            completed_on=milestone.completed_on,
            completion_comment=milestone.completion_comment,
        )

    # Un hito cumplido se cierra aunque llegue tarde: no se convierte en alerta viva.
    if milestone.manual_status is DeadlineStatus.COMPLETED:
        return alert(
            severity=AlertSeverity.LOW,
            display_status=DeadlineDisplayStatus.COMPLETED,
            band=MilestoneBand.CLOSED,
            closed=True,
        )
    # Lo comprado no dispara la alerta de tarde, y el estado manual nunca la baja.
    if milestone.purchased is True:
        return None
    if milestone.lead_time_days is None:
        return alert(
            severity=AlertSeverity.MEDIUM,
            display_status=DeadlineDisplayStatus.AT_RISK,
            band=MilestoneBand.NO_EVIDENCE,
            missing_evidence_reason=MISSING_LEAD_TIME,
        )
    if milestone.purchased is None:
        return alert(
            severity=AlertSeverity.MEDIUM,
            display_status=DeadlineDisplayStatus.AT_RISK,
            band=MilestoneBand.NO_EVIDENCE,
            missing_evidence_reason=MISSING_PURCHASE_STATE,
        )

    remaining = Decimal((milestone.due_date - as_of).days)
    if remaining < 0:
        return alert(
            severity=AlertSeverity.CRITICAL,
            display_status=DeadlineDisplayStatus.OVERDUE,
            band=MilestoneBand.LATE,
        )
    if remaining < config.window_days(milestone.lead_time_days, critical=critical):
        return alert(
            severity=AlertSeverity.HIGH,
            display_status=DeadlineDisplayStatus.AT_RISK,
            band=MilestoneBand.FAIR,
        )
    return None


def evaluate_package_milestone_alerts(
    milestones: Iterable[PackageMilestone],
    *,
    as_of: date,
    config: ProcurementBandConfig | None = None,
    critical: bool = False,
) -> tuple[PackageMilestoneAlert, ...]:
    """Alerts of the milestones, in the order they were given and with stable identity."""

    bands = config or ProcurementBandConfig()
    return tuple(
        alert
        for alert in (
            _evaluate_one(milestone, as_of=as_of, config=bands, critical=critical)
            for milestone in milestones
        )
        if alert is not None
    )
