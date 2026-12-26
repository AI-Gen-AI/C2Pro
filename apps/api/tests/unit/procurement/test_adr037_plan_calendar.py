from datetime import date, timedelta
from uuid import UUID

from src.procurement.domain.package_deadlines import (
    DeadlineValue,
    ProcurementTimingOrigin,
    TimingEvidence,
)
from src.procurement.domain.package_status_risk import PackageStatus
from src.procurement.domain.plan_calendar import project_purchase_calendar
from src.procurement.domain.plan_projection import (
    PlanPackage,
    PurchasePolicy,
    project_purchase_plan,
)

AS_OF = date(2026, 12, 26)
SOURCE = TimingEvidence(ProcurementTimingOrigin.USER_CONFIRMED, "confirmation:1")
ESTIMATE = TimingEvidence(ProcurementTimingOrigin.C2PRO_ESTIMATE, "estimate:1")


def _package(number, days, *, duration=30, purchased=False, source=SOURCE):
    return PlanPackage(
        id=UUID(int=number), reference=f"COM-{number:02}",
        status=PackageStatus.ORDER_ISSUED if purchased else PackageStatus.PENDING_OFFERS,
        has_issue_evidence=purchased,
        buy_by=DeadlineValue(AS_OF + timedelta(days=days), (source,)) if days is not None else None,
        lead_days=duration, critical=False,
    )


def _calendar(*packages):
    return project_purchase_calendar(project_purchase_plan(packages, as_of=AS_OF, policy=PurchasePolicy()))


def _days(rows):
    return [row.days_remaining for row in rows]


def test_windows_are_cumulative_and_include_today_and_boundary_days():
    result = _calendar(*(_package(i, day) for i, day in enumerate([91, 90, 89, 61, 60, 59, 31, 30, 29, 0, -1])))
    assert _days(result.next_30_days) == [0, 29, 30]
    assert _days(result.next_60_days) == [0, 29, 30, 31, 59, 60]
    assert _days(result.next_90_days) == [0, 29, 30, 31, 59, 60, 61, 89, 90]


def test_calendar_uses_deadline_not_urgency_and_excludes_unconfirmed_and_purchased():
    earlier = _package(1, 10, duration=4)
    tie = _package(2, 10, duration=90)
    later = _package(3, 15, duration=90)
    purchased = _package(4, 1, purchased=True)
    unconfirmed = _package(5, 5, source=ESTIMATE)
    no_deadline = _package(6, None)
    plan = project_purchase_plan(
        [later, tie, purchased, no_deadline, earlier, earlier, unconfirmed], as_of=AS_OF, policy=PurchasePolicy(),
    )
    assert plan[0].package is tie
    calendar = project_purchase_calendar(plan)
    assert [row.package for row in calendar.next_30_days] == [earlier, tie, later]
    assert all(any(row is original for original in plan) for row in calendar.next_90_days)


def test_no_actionable_persisted_limit_produces_empty_windows():
    result = _calendar(_package(1, -1), _package(2, None), _package(3, 1, purchased=True))
    assert result.next_30_days == result.next_60_days == result.next_90_days == ()
