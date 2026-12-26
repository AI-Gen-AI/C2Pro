"""C2 launch limit for verified supply and subcontract paths (ADR-037 D4)."""

from dataclasses import dataclass, replace
from datetime import timedelta
from enum import StrEnum

from src.procurement.domain.package_deadlines import (
    BuyBy,
    DeadlineValue,
    OnSiteDate,
    ProcurementDuration,
    ProcurementTimingOrigin,
    TimingEvidence,
)
from src.procurement.domain.plan_mixed_sequence import VerifiedMixedSequence, dependent_mixed_buy_by
from src.procurement.domain.plan_timing_confirmation import ApprovedActivity, PackageTimingRevision


class MixedRelationship(StrEnum):
    INDEPENDENT = "independent"
    DEPENDENT = "dependent"


@dataclass(frozen=True, slots=True)
class PurchaseAnchors:
    needed_on_site: OnSiteDate | None = None
    execution_start: OnSiteDate | None = None


def confirmed_purchase_anchors(
    revision: PackageTimingRevision | None, *, verified_current_activity: ApprovedActivity | None,
) -> PurchaseAnchors:
    """No current authority or saved confirmation means no operative dates."""
    if (revision is None or not revision.confirmed or revision.confirmed_at is None
            or verified_current_activity is None or revision.activity != verified_current_activity):
        return PurchaseAnchors()
    activity = verified_current_activity
    if (revision.scope.tenant_id, revision.scope.project_id) != (activity.tenant_id, activity.project_id):
        return PurchaseAnchors()
    needed = revision.values.required_on_site
    return PurchaseAnchors(
        OnSiteDate(needed, TimingEvidence(
            ProcurementTimingOrigin.USER_CONFIRMED, f"purchase-plan:{revision.scope.package_id}:{revision.version}",
        )) if needed is not None else None,
        OnSiteDate(activity.approved_start, TimingEvidence(
            ProcurementTimingOrigin.APPROVED_SOURCE, f"{activity.schedule_revision_id}:{activity.locator}",
        )),
    )


@dataclass(frozen=True, slots=True)
class SupplyPath:
    needed_on_site: OnSiteDate | None = None
    fabrication: ProcurementDuration | None = None
    transport: ProcurementDuration | None = None
    purchase_cycle: ProcurementDuration | None = None


@dataclass(frozen=True, slots=True)
class SubcontractPath:
    execution_start: OnSiteDate | None = None
    mobilization: ProcurementDuration | None = None
    contracting_cycle: ProcurementDuration | None = None


def _verified(evidence: TimingEvidence) -> bool:
    return evidence.origin is not ProcurementTimingOrigin.C2PRO_ESTIMATE


def _path(
    anchor_name: str,
    anchor: OnSiteDate | None,
    terms: tuple[tuple[str, ProcurementDuration | None], ...],
) -> BuyBy:
    dates = ((anchor_name, anchor),)
    gaps = tuple(name for name, item in (*dates, *terms) if item is None or not _verified(item.evidence))
    if anchor is None or gaps:
        return BuyBy(missing_inputs=gaps)
    active = tuple(duration for _, duration in terms if duration is not None)
    days = sum(duration.calendar_days for duration in active)
    try:
        limit = anchor.value - timedelta(days=days)
    except OverflowError:
        return BuyBy(missing_inputs=("buy_by_out_of_range",))
    sources = tuple(dict.fromkeys((anchor.evidence, *(duration.evidence for duration in active))))
    return BuyBy(DeadlineValue(limit, sources), days)


def supply_buy_by(path: SupplyPath) -> BuyBy:
    return _path("needed_on_site", path.needed_on_site, (
        ("fabrication", path.fabrication), ("transport", path.transport), ("purchase_cycle", path.purchase_cycle),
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
