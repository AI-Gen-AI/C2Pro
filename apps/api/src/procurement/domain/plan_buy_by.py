"""C2 launch limit for verified supply and subcontract paths (ADR-037 D4)."""

from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from enum import StrEnum
from uuid import UUID

from src.procurement.domain.package_deadlines import (
    BuyBy,
    DeadlineValue,
    NotApplicable,
    OnSiteDate,
    ProcurementDuration,
    ProcurementTimingOrigin,
    TimingEvidence,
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
    """Etapas guardadas del recorrido más el ciclo de compra de D4."""

    needed_on_site: OnSiteDate | None = None
    fabrication: ProcurementDuration | NotApplicable | None = None
    inspection_or_fat: ProcurementDuration | NotApplicable | None = None
    transport: ProcurementDuration | NotApplicable | None = None
    customs: ProcurementDuration | NotApplicable | None = None
    purchase_cycle: ProcurementDuration | NotApplicable | None = None


@dataclass(frozen=True, slots=True)
class SubcontractPath:
    execution_start: OnSiteDate | None = None
    mobilization: ProcurementDuration | NotApplicable | None = None
    contracting_cycle: ProcurementDuration | NotApplicable | None = None



def _verified(evidence: TimingEvidence) -> bool:
    return evidence.origin is not ProcurementTimingOrigin.C2PRO_ESTIMATE


def _path(
    anchor_name: str,
    anchor: OnSiteDate | None,
    terms: tuple[tuple[str, ProcurementDuration | NotApplicable | None], ...],
) -> BuyBy:
    # «No aplica» no suma días pero deja su evidencia; «sin dato» no calcula nada.
    missing = tuple(name for name, item in terms if item is None)
    if anchor is None:
        return BuyBy(missing_inputs=tuple(dict.fromkeys((anchor_name, *missing))))
    if missing:
        return BuyBy(missing_inputs=missing)
    active = tuple(
        (name, item) for name, item in terms if isinstance(item, ProcurementDuration)
    )
    # «No aplica» también tiene que estar acreditado: una etapa que se salta con evidencia
    # estimada no es un dato verificado, y su evidencia no puede viajar como fuente.
    estimated = tuple(
        name for name, item in terms
        if isinstance(item, (ProcurementDuration, NotApplicable)) and not _verified(item.evidence)
    )
    if estimated:
        return BuyBy(missing_inputs=estimated)
    if not _verified(anchor.evidence):
        return BuyBy(missing_inputs=(anchor_name,))
    days = sum(item.calendar_days for _, item in active)
    try:
        limit = anchor.value - timedelta(days=days)
    except OverflowError:
        return BuyBy(missing_inputs=("buy_by_out_of_range",))
    evidence = [anchor.evidence]
    for _, item in terms:
        if isinstance(item, (ProcurementDuration, NotApplicable)):
            evidence.append(item.evidence)
    return BuyBy(DeadlineValue(limit, tuple(dict.fromkeys(evidence))), days)


def supply_buy_by(path: SupplyPath) -> BuyBy:
    return _path("needed_on_site", path.needed_on_site, (
        ("fabrication", path.fabrication),
        ("inspection_or_fat", path.inspection_or_fat),
        ("transport", path.transport),
        ("customs", path.customs),
        ("purchase_cycle", path.purchase_cycle),
    ))


def subcontract_buy_by(path: SubcontractPath) -> BuyBy:
    return _path("execution_start", path.execution_start, (
        ("mobilization", path.mobilization), ("contracting_cycle", path.contracting_cycle),
    ))


def mixed_buy_by(
    supply: SupplyPath, subcontract: SubcontractPath, *,
    relationship: MixedRelationship | None, relationship_evidence: TimingEvidence | None,
    sequence: VerifiedMixedSequence | None = None,
) -> BuyBy:
    if relationship is None or relationship_evidence is None or not _verified(relationship_evidence):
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
