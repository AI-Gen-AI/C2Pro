"""ADR-037 D3/D4: derive package deadlines only from an explicit delivery plan.

The calculation is calendar-day and side-effect free. It does not edit approved
schedules, convert Incoterms into days, or use category defaults.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from enum import StrEnum


class ProcurementTimingOrigin(StrEnum):
    APPROVED_SOURCE = "approved_source"
    USER_CONFIRMED = "user_confirmed"
    SUPPLIER_CONFIRMED = "supplier_confirmed"
    # Valor por defecto del proyecto (por ejemplo el ciclo de compra): no es una
    # confirmación de nadie sobre este paquete, así que no puede viajar como tal.
    PROJECT_DEFAULT = "project_default"
    C2PRO_ESTIMATE = "c2pro_estimate"


@dataclass(frozen=True, slots=True)
class TimingEvidence:
    origin: ProcurementTimingOrigin
    source_ref: str

    def __post_init__(self) -> None:
        if not self.source_ref.strip():
            raise ValueError("timing evidence requires a source reference")


@dataclass(frozen=True, slots=True)
class OnSiteDate:
    value: date
    evidence: TimingEvidence


@dataclass(frozen=True, slots=True)
class ProcurementDuration:
    calendar_days: int
    evidence: TimingEvidence

    def __post_init__(self) -> None:
        if type(self.calendar_days) is not int or self.calendar_days < 0:
            raise ValueError("procurement duration must be a nonnegative integer in calendar days")


class FulfillmentStage(StrEnum):
    FABRICATION = "fabrication"
    TRANSPORT = "transport"
    INSPECTION_OR_FAT = "inspection_or_fat"
    CUSTOMS = "customs"


@dataclass(frozen=True, slots=True)
class NotApplicable:
    evidence: TimingEvidence


@dataclass(frozen=True, slots=True)
class RouteStep:
    duration: ProcurementDuration
    # () explicitly says the stage can start at award. None means order/overlap is unknown.
    predecessors: tuple[FulfillmentStage, ...] | None


@dataclass(frozen=True, slots=True)
class Route:
    stages: Mapping[FulfillmentStage, RouteStep | NotApplicable | None]
    order_evidence: TimingEvidence | None


# Derived dates can depend on several distinct inputs; retain them independently rather
# than collapse source refs into a synthetic user confirmation.
@dataclass(frozen=True, slots=True)
class DeadlineValue:
    value: date
    sources: tuple[TimingEvidence, ...]

    @property
    def is_estimate(self) -> bool:
        return any(source.origin == ProcurementTimingOrigin.C2PRO_ESTIMATE for source in self.sources)


@dataclass(frozen=True, slots=True)
class BuyBy:
    """Verified launch limit and the duration of its controlling path, when known."""

    limit: DeadlineValue | None = None
    lead_days: int | None = None
    missing_inputs: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class PackageDeadlines:
    award_by: DeadlineValue | None = None
    request_offers_by: DeadlineValue | None = None
    missing_inputs: tuple[str, ...] = ()


def _delivery_days(route: Route) -> tuple[int | None, tuple[str, ...]]:
    unknown: list[str] = []
    active: dict[FulfillmentStage, RouteStep] = {}
    for stage in FulfillmentStage:
        entry = route.stages.get(stage)
        if entry is None:
            unknown.append(stage.value)
        elif isinstance(entry, RouteStep):
            active[stage] = entry
            if entry.predecessors is None:
                unknown.append(f"{stage.value}.predecessors")
    if active and route.order_evidence is None:
        unknown.append("delivery_order_evidence")
    if unknown:
        return None, tuple(unknown)

    visiting: set[FulfillmentStage] = set()
    finish: dict[FulfillmentStage, int] = {}

    def end(stage: FulfillmentStage) -> int:
        if stage in finish:
            return finish[stage]
        if stage in visiting:
            raise ValueError("delivery steps cannot depend on each other in a cycle")
        if stage not in active:
            raise ValueError("a delivery predecessor must be an applicable stage")
        visiting.add(stage)
        entry = active[stage]
        predecessors = entry.predecessors or ()
        if len(set(predecessors)) != len(predecessors):
            raise ValueError("a delivery predecessor cannot appear twice")
        finish[stage] = entry.duration.calendar_days + max((end(p) for p in predecessors), default=0)
        visiting.remove(stage)
        return finish[stage]

    return max((end(stage) for stage in active), default=0), ()


def calculate_package_deadlines(
    *, on_site: OnSiteDate | None, route: Route,
    request_offers: ProcurementDuration | NotApplicable | None,
    award: ProcurementDuration | NotApplicable | None,
) -> PackageDeadlines:
    """Find the award deadline, then the request deadline, without double-counting parallel work."""
    lead_days, route_gaps = _delivery_days(route)
    tender = (("request_offers", request_offers), ("award", award))
    gaps = (
        *(() if on_site is not None else ("required_on_site",)), *route_gaps,
        *(stage for stage, timing in tender if timing is None),
    )
    if on_site is None or lead_days is None:
        return PackageDeadlines(missing_inputs=gaps)

    route_evidence = [on_site.evidence]
    for stage in FulfillmentStage:
        step = route.stages.get(stage)
        if isinstance(step, RouteStep):
            route_evidence.append(step.duration.evidence)
        elif isinstance(step, NotApplicable):
            route_evidence.append(step.evidence)
    if route.order_evidence is not None:
        route_evidence.append(route.order_evidence)
    try:
        award_by = DeadlineValue(on_site.value - timedelta(days=lead_days), tuple(dict.fromkeys(route_evidence)))
    except OverflowError:
        return PackageDeadlines(missing_inputs=(*gaps, "award_date_out_of_range"))
    request_by = None
    if request_offers is not None and award is not None:
        lead = sum(entry.calendar_days for entry in (request_offers, award) if isinstance(entry, ProcurementDuration))
        sources = tuple(dict.fromkeys((*award_by.sources, request_offers.evidence, award.evidence)))
        try:
            request_by = DeadlineValue(award_by.value - timedelta(days=lead), sources)
        except OverflowError:
            gaps = (*gaps, "request_offers_date_out_of_range")
    return PackageDeadlines(award_by, request_by, gaps)
