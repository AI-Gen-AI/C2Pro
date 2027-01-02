"""C2 launch limit for verified supply and subcontract paths (ADR-037 D4)."""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from enum import StrEnum
from uuid import UUID

from src.procurement.domain.package_deadlines import (
    BuyBy,
    DeadlineValue,
    FulfillmentStage,
    NotApplicable,
    OnSiteDate,
    ProcurementDuration,
    ProcurementTimingOrigin,
    Route,
    RouteStep,
    TimingEvidence,
    _delivery_days,
)
from src.procurement.domain.plan_mixed_sequence import VerifiedMixedSequence, dependent_mixed_buy_by
from src.procurement.domain.plan_timing_confirmation import ApprovedActivity, TimingScope


class MixedRelationship(StrEnum):
    INDEPENDENT = "independent"
    DEPENDENT = "dependent"


@dataclass(frozen=True, slots=True)
class PurchaseAnchors:
    needed_on_site: OnSiteDate | None = None
    execution_start: OnSiteDate | None = None


def persisted_purchase_anchors(
    *,
    scope: TimingScope,
    required_on_site: date | None,
    timing_confirmed_at: datetime | None,
    timing_confirmed_by: UUID | None,
    verified_current_activity: ApprovedActivity | None,
    evidence_ref: str | None = None,
) -> PurchaseAnchors:
    """Anchors come from the confirmation the plan already stores (ADR-037 D4).

    Nada de borradores: sin fecha y autor de confirmación persistidos, o sin actividad aprobada
    vigente que la respalde, no hay fechas operativas. La pantalla dirá «sin fecha confirmada» en
    vez de inventar una.
    """

    if timing_confirmed_at is None or timing_confirmed_by is None or verified_current_activity is None:
        return PurchaseAnchors()
    if timing_confirmed_at.tzinfo is None or timing_confirmed_at.utcoffset() is None:
        raise ValueError("confirmation time requires a timezone")
    activity = verified_current_activity
    if (scope.tenant_id, scope.project_id) != (activity.tenant_id, activity.project_id):
        return PurchaseAnchors()
    reference = (evidence_ref or "").strip() or (
        f"purchase-plan:{scope.package_id}:{timing_confirmed_at.astimezone(UTC).isoformat()}"
    )
    needed = (
        OnSiteDate(
            required_on_site,
            TimingEvidence(ProcurementTimingOrigin.USER_CONFIRMED, reference),
        )
        if required_on_site is not None
        else None
    )
    return PurchaseAnchors(
        needed,
        OnSiteDate(
            activity.approved_start,
            TimingEvidence(
                ProcurementTimingOrigin.APPROVED_SOURCE,
                f"{activity.schedule_revision_id}:{activity.locator}",
            ),
        ),
    )


@dataclass(frozen=True, slots=True)
class SupplyPath:
    """Etapas guardadas del recorrido más el ciclo de compra de D4.

    ``predecessors`` es el orden guardado de cada etapa: ``()`` significa que puede
    arrancar en adjudicación y ``None`` que el orden se desconoce. Sin orden no se
    calcula plazo: sumar en serie etapas que van en paralelo alarga el plazo de más.
    """

    needed_on_site: OnSiteDate | None = None
    fabrication: ProcurementDuration | NotApplicable | None = None
    inspection_or_fat: ProcurementDuration | NotApplicable | None = None
    transport: ProcurementDuration | NotApplicable | None = None
    customs: ProcurementDuration | NotApplicable | None = None
    purchase_cycle: ProcurementDuration | NotApplicable | None = None
    predecessors: Mapping[str, tuple[str, ...] | None] | None = None
    order_evidence: TimingEvidence | None = None


@dataclass(frozen=True, slots=True)
class SubcontractPath:
    execution_start: OnSiteDate | None = None
    mobilization: ProcurementDuration | NotApplicable | None = None
    contracting_cycle: ProcurementDuration | NotApplicable | None = None
    order_evidence: TimingEvidence | None = None



def _stage_steps(
    terms: tuple[tuple[FulfillmentStage, ProcurementDuration | NotApplicable | None], ...],
    predecessors: Mapping[str, tuple[str, ...] | None] | None,
) -> tuple[dict[FulfillmentStage, RouteStep | NotApplicable], tuple[str, ...]]:
    """Etapas aplicables con su orden guardado; los huecos se nombran, no se rellenan."""

    missing: list[str] = []
    stages: dict[FulfillmentStage, RouteStep | NotApplicable] = {}
    for stage, item in terms:
        if item is None:
            missing.append(stage.value)
        elif isinstance(item, NotApplicable):
            stages[stage] = item
        else:
            order = predecessors.get(stage.value) if predecessors is not None else None
            if order is None:
                missing.append(f"{stage.value}.predecessors")
                continue
            try:
                stages[stage] = RouteStep(item, tuple(FulfillmentStage(name) for name in order))
            except ValueError:
                # Un predecesor que no es una etapa conocida deja el paquete sin plazo;
                # no puede tumbar la lectura del plan entero.
                missing.append(f"{stage.value}.predecessors")
    return stages, tuple(missing)


def _path(
    anchor_name: str,
    anchor: OnSiteDate | None,
    terms: tuple[tuple[FulfillmentStage, ProcurementDuration | NotApplicable | None], ...],
    *,
    predecessors: Mapping[str, tuple[str, ...] | None] | None,
    order_evidence: TimingEvidence | None,
    leading: ProcurementDuration | NotApplicable | None = None,
    leading_name: str = "purchase_cycle",
) -> BuyBy:
    """«Comprar antes de»: la fecha ancla menos la cadena más larga del recorrido.

    ``leading`` es lo que va delante de todo el recorrido (el ciclo de compra de D4).
    Una etapa estimada no invalida el cálculo: el límite sale marcado como estimado
    (``DeadlineValue.is_estimate``) y nunca se presenta como firme.
    """

    stages, missing = _stage_steps(terms, predecessors)
    if anchor is None:
        return BuyBy(missing_inputs=tuple(dict.fromkeys((anchor_name, *missing))))
    if leading is None:
        return BuyBy(missing_inputs=tuple(dict.fromkeys((*missing, leading_name))))
    if missing:
        return BuyBy(missing_inputs=missing)
    if order_evidence is None:
        return BuyBy(missing_inputs=("delivery_order_evidence",))
    try:
        route_days, route_gaps = _delivery_days(Route(stages=stages, order_evidence=order_evidence))
    except ValueError as error:
        return BuyBy(missing_inputs=(str(error),))
    if route_days is None:
        return BuyBy(missing_inputs=route_gaps)
    leading_days = leading.calendar_days if isinstance(leading, ProcurementDuration) else 0
    days = leading_days + route_days
    try:
        limit = anchor.value - timedelta(days=days)
    except OverflowError:
        return BuyBy(missing_inputs=("buy_by_out_of_range",))
    evidence = [anchor.evidence, order_evidence]
    if isinstance(leading, (ProcurementDuration, NotApplicable)):
        evidence.append(leading.evidence)
    for item in stages.values():
        evidence.append(item.duration.evidence if isinstance(item, RouteStep) else item.evidence)
    return BuyBy(DeadlineValue(limit, tuple(dict.fromkeys(evidence))), days)


def supply_buy_by(path: SupplyPath) -> BuyBy:
    return _path(
        "needed_on_site",
        path.needed_on_site,
        (
            (FulfillmentStage.FABRICATION, path.fabrication),
            (FulfillmentStage.INSPECTION_OR_FAT, path.inspection_or_fat),
            (FulfillmentStage.TRANSPORT, path.transport),
            (FulfillmentStage.CUSTOMS, path.customs),
        ),
        predecessors=path.predecessors,
        order_evidence=path.order_evidence,
        leading=path.purchase_cycle,
    )


def subcontract_buy_by(path: SubcontractPath) -> BuyBy:
    """Contratar y luego movilizar: dos pasos en serie, sin etapas paralelas."""

    missing = tuple(
        name for name, item in (("mobilization", path.mobilization), ("contracting_cycle", path.contracting_cycle))
        if item is None
    )
    if path.execution_start is None:
        return BuyBy(missing_inputs=tuple(dict.fromkeys(("execution_start", *missing))))
    if missing:
        return BuyBy(missing_inputs=missing)
    mobilization = path.mobilization
    cycle = path.contracting_cycle
    assert mobilization is not None and cycle is not None
    days = sum(
        item.calendar_days
        for item in (mobilization, cycle)
        if isinstance(item, ProcurementDuration)
    )
    try:
        limit = path.execution_start.value - timedelta(days=days)
    except OverflowError:
        return BuyBy(missing_inputs=("buy_by_out_of_range",))
    evidence = [path.execution_start.evidence]
    for item in (mobilization, cycle):
        evidence.append(item.evidence)
    if path.order_evidence is not None:
        evidence.append(path.order_evidence)
    return BuyBy(DeadlineValue(limit, tuple(dict.fromkeys(evidence))), days)


def mixed_buy_by(
    supply: SupplyPath, subcontract: SubcontractPath, *,
    relationship: MixedRelationship | None, relationship_evidence: TimingEvidence | None,
    sequence: VerifiedMixedSequence | None = None,
) -> BuyBy:
    if relationship is None or relationship_evidence is None:
        return BuyBy(missing_inputs=("verified_mixed_relationship",))
    if relationship is MixedRelationship.DEPENDENT:
        result = dependent_mixed_buy_by(
            onsite=supply.needed_on_site, execution_start=subcontract.execution_start, sequence=sequence,
        )
        if result.limit is None:
            return result
        evidence = tuple(dict.fromkeys((*result.limit.sources, relationship_evidence)))
        return replace(result, limit=DeadlineValue(result.limit.value, evidence))
    left, right = supply_buy_by(supply), subcontract_buy_by(subcontract)
    if left.limit is None or right.limit is None:
        return BuyBy(missing_inputs=tuple(dict.fromkeys((*left.missing_inputs, *right.missing_inputs))))
    first = min(left.limit.value, right.limit.value)
    controlling = tuple(item for item in (left, right) if item.limit is not None and item.limit.value == first)
    # Both paths need to be verified, even when only one controls the deadline.
    evidence = tuple(dict.fromkeys((*left.limit.sources, *right.limit.sources, relationship_evidence)))
    durations = {item.lead_days for item in controlling}
    if len(durations) != 1:
        return BuyBy(DeadlineValue(first, evidence), missing_inputs=("unique_controlling_path_duration",))
    return BuyBy(DeadlineValue(first, evidence), durations.pop())
