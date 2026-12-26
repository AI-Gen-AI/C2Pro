"""Shared read rules for the purchase plan, independent of storage and presentation."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from uuid import UUID

from src.procurement.domain.package_deadlines import DeadlineValue
from src.procurement.domain.package_status_risk import PackageStatus


class Coverage(StrEnum):
    COVERED = "covered"
    PARTIAL = "partial"
    IN_PROGRESS = "in_progress"
    PENDING = "pending"
    NO_PURCHASES = "no_purchases"


class PurchaseBand(StrEnum):
    LATE = "late"
    TIGHT = "tight"
    ON_TIME = "on_time"


_PURCHASED = frozenset({
    PackageStatus.ORDER_ISSUED, PackageStatus.IN_FABRICATION,
    PackageStatus.IN_TRANSIT, PackageStatus.RECEIVED_ON_SITE,
})
_STARTED = frozenset({PackageStatus.IN_OFFERS, PackageStatus.AWARDED})


@dataclass(frozen=True, slots=True)
class PurchasePolicy:
    standard_percent: int = 25
    critical_percent: int = 50
    minimum_days: int = 3

    def __post_init__(self) -> None:
        if not 0 <= self.standard_percent <= self.critical_percent <= 100 or self.minimum_days < 0:
            raise ValueError("invalid purchase deadline policy")


@dataclass(frozen=True, slots=True)
class PlanPackage:
    id: UUID
    reference: str
    status: PackageStatus | None
    has_issue_evidence: bool = False
    buy_by: DeadlineValue | None = None
    lead_days: int | None = None
    critical: bool | None = None

    def __post_init__(self) -> None:
        if self.lead_days is not None and self.lead_days < 0:
            raise ValueError("purchase lead time cannot be negative")

    @property
    def purchased(self) -> bool:
        return self.has_issue_evidence and self.status in _PURCHASED

    @property
    def confirmed_limit(self) -> date | None:
        limit = self.buy_by
        return limit.value if limit and limit.sources and not limit.is_estimate else None


@dataclass(frozen=True, slots=True)
class PlanRow:
    package: PlanPackage
    days_remaining: int | None
    band: PurchaseBand | None


@dataclass(frozen=True, slots=True)
class BranchCoverage:
    # None is an evidence gap, not a sixth coverage state.
    state: Coverage | None
    outstanding: tuple[PlanRow, ...]
    first_open_limit: PlanRow | None


_PRIORITY = {PurchaseBand.LATE: 0, PurchaseBand.TIGHT: 1, PurchaseBand.ON_TIME: 2}


def evaluate_purchase_band(
    days_remaining: int | None, *, lead_days: int | None, critical: bool | None,
    fulfilled: bool, policy: PurchasePolicy,
) -> PurchaseBand | None:
    """The same strict, fractional-day threshold for the plan and C4 alerts."""
    if fulfilled or days_remaining is None:
        return None
    if days_remaining < 0:
        return PurchaseBand.LATE
    if lead_days is None or critical is None:
        return None
    ratio = policy.critical_percent if critical else policy.standard_percent
    threshold = max(policy.minimum_days * 100, lead_days * ratio)
    return PurchaseBand.TIGHT if days_remaining * 100 < threshold else PurchaseBand.ON_TIME


def _project_row(package: PlanPackage, *, as_of: date, policy: PurchasePolicy) -> PlanRow:
    limit = package.confirmed_limit
    days = (limit - as_of).days if limit is not None else None
    band = evaluate_purchase_band(
        days, lead_days=package.lead_days, critical=package.critical,
        fulfilled=package.purchased, policy=policy,
    )
    return PlanRow(package, days, band)


def _urgency(row: PlanRow) -> tuple[int, date, str, UUID]:
    rank = 3 if row.package.purchased else _PRIORITY[row.band] if row.band is not None else 4
    return rank, row.package.confirmed_limit or date.max, row.package.reference, row.package.id


def project_purchase_plan(
    packages: Iterable[PlanPackage], *, as_of: date, policy: PurchasePolicy,
) -> tuple[PlanRow, ...]:
    """Use unique package identities; reject contradictory copies rather than choosing one."""
    unique: dict[UUID, PlanPackage] = {}
    for package in packages:
        if unique.setdefault(package.id, package) != package:
            raise ValueError("conflicting versions of a package in a single projection")
    return tuple(sorted((_project_row(p, as_of=as_of, policy=policy) for p in unique.values()), key=_urgency))


def summarize_branch(rows: Iterable[PlanRow]) -> BranchCoverage:
    unique: dict[UUID, PlanRow] = {}
    for row in rows:
        if unique.setdefault(row.package.id, row) != row:
            raise ValueError("conflicting versions of a package in a single branch")
    outstanding = tuple(sorted((r for r in unique.values() if not r.package.purchased), key=_urgency))
    state = None
    if not unique:
        state = Coverage.NO_PURCHASES
    elif not outstanding:
        state = Coverage.COVERED
    elif len(outstanding) < len(unique):
        state = Coverage.PARTIAL
    elif any(r.package.status in _STARTED for r in outstanding):
        state = Coverage.IN_PROGRESS
    elif all(r.package.status == PackageStatus.PENDING_OFFERS for r in outstanding):
        state = Coverage.PENDING
    dated = (r for r in outstanding if r.days_remaining is not None)
    first = min(dated, key=lambda r: (r.package.confirmed_limit or date.max, r.package.reference, r.package.id), default=None)
    return BranchCoverage(state, outstanding, first)
