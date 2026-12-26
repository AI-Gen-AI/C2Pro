"""Calendar derived only from the shared purchasing projection."""

from dataclasses import dataclass
from typing import TypeAlias

from src.procurement.domain.plan_projection import PlanRow

OrderedPlanRows: TypeAlias = tuple[PlanRow, ...]


@dataclass(frozen=True, slots=True)
class PurchaseCalendar:
    next_30_days: OrderedPlanRows
    next_60_days: OrderedPlanRows
    next_90_days: OrderedPlanRows


def project_purchase_calendar(plan: OrderedPlanRows) -> PurchaseCalendar:
    """Inclusive, cumulative date windows; today is actionable, overdue is not upcoming."""
    upcoming = sorted(
        (row for row in plan if not row.package.purchased and row.days_remaining is not None
         and 0 <= row.days_remaining <= 90),
        key=lambda row: (row.days_remaining, row.package.reference, row.package.id),
    )

    def through(days: int) -> OrderedPlanRows:
        return tuple(row for row in upcoming if row.days_remaining is not None and row.days_remaining <= days)

    return PurchaseCalendar(through(30), through(60), tuple(upcoming))
