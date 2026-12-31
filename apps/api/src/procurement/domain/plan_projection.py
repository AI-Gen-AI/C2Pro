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
        """El límite que alguien confirmó. Un estimado no es una confirmación."""

        limit = self.buy_by
        return limit.value if limit and limit.sources and not limit.is_estimate else None

    @property
    def estimated_limit(self) -> date | None:
<<<<<<< HEAD
        """El límite estimado por C2Pro. Se enseña marcado; nunca cuenta como confirmado."""
=======
        """El límite estimado por C2Pro: cuenta para el plazo, pero marcado."""
>>>>>>> origin/feat/jv1-c4-plan-alertas-compras

        limit = self.buy_by
        return limit.value if limit and limit.sources and limit.is_estimate else None

    @property
    def shown_limit(self) -> date | None:
        return self.confirmed_limit if self.confirmed_limit is not None else self.estimated_limit

    @property
    def limit_is_estimate(self) -> bool:
        return self.estimated_limit is not None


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


def _project_row(package: PlanPackage, *, as_of: date, policy: PurchasePolicy) -> PlanRow:
<<<<<<< HEAD
    # El estimado también da días y banda: se enseña marcado, no se esconde. Si no, el
    # calendario no puede incluirlo y el paquete parece no tener plazo.
=======
    # El estimado también da días y banda: se enseña marcado, no se esconde.
>>>>>>> origin/feat/jv1-c4-plan-alertas-compras
    limit = package.shown_limit
    days = (limit - as_of).days if limit is not None else None
    band = None
    if not package.purchased and days is not None:
        if days < 0:
            band = PurchaseBand.LATE
        elif package.lead_days is not None and package.critical is not None:
            ratio = policy.critical_percent if package.critical else policy.standard_percent
            threshold_in_hundredths = max(policy.minimum_days * 100, package.lead_days * ratio)
            band = PurchaseBand.TIGHT if days * 100 < threshold_in_hundredths else PurchaseBand.ON_TIME
    return PlanRow(package, days, band)


def _urgency(row: PlanRow) -> tuple[int, date, str, UUID]:
    rank = 3 if row.package.purchased else _PRIORITY[row.band] if row.band is not None else 4
    # Se ordena por la fecha límite que se enseña —confirmada o estimada—, no sólo por la
    # confirmada: si no, un paquete con límite estimado anterior se colocaría detrás de uno
    # confirmado posterior y la lista diría lo contrario de la fecha que muestra cada fila.
    return rank, row.package.shown_limit or date.max, row.package.reference, row.package.id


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
    first = min(dated, key=lambda r: (r.package.shown_limit or date.max, r.package.reference, r.package.id), default=None)
    return BranchCoverage(state, outstanding, first)
