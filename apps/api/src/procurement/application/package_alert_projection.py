"""Join C2 read-side evidence with the C4 milestone evaluator (no IO or writes)."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date
from uuid import UUID

from src.alerts.domain.contract_deadline import DeadlineStatus
from src.procurement.domain.package_deadlines import (
    DeadlineValue,
    PackageDeadlines,
)
from src.procurement.domain.package_milestone_alerts import (
    MilestoneKind,
    PackageMilestone,
    PackageMilestoneAlert,
    evaluate_package_milestone_alerts,
)
from src.procurement.domain.package_status_risk import PlannedArrival
from src.procurement.domain.plan_buy_by import confirmed_purchase_anchors
from src.procurement.domain.plan_projection import PlanRow, PurchasePolicy
from src.procurement.domain.plan_timing_confirmation import ApprovedActivity, PackageTimingRevision


@dataclass(frozen=True, slots=True)
class MilestoneUpdate:
    """An explicitly confirmed and documented completion, or a manual forecast."""

    status: DeadlineStatus
    completed_on: date | None = None
    comment: str | None = None


@dataclass(frozen=True, slots=True)
class PackageAlertInput:
    row: PlanRow
    timing: PackageTimingRevision | None
    current_activity: ApprovedActivity | None
    activity_name: str | None
    tender_deadlines: PackageDeadlines = PackageDeadlines()
    arrival: PlannedArrival | None = None
    updates: Mapping[MilestoneKind, MilestoneUpdate] = field(default_factory=dict)


_TITLES = {
    MilestoneKind.REQUEST_OFFERS: "Pedir ofertas antes de",
    MilestoneKind.AWARD: "Adjudicar antes de",
    MilestoneKind.BUY_BEFORE: "Comprar antes de",
    MilestoneKind.ARRIVAL: "Fecha necesaria en obra",
}


def _current_confirmed_timing(
    item: PackageAlertInput,
    *,
    tenant_id: UUID,
    project_id: UUID,
    as_of: date,
) -> PackageTimingRevision | None:
    timing = item.timing
    if timing is None:
        return None
    scope = timing.scope
    if (scope.tenant_id, scope.project_id, scope.package_id) != (
        tenant_id,
        project_id,
        item.row.package.id,
    ):
        raise ValueError("purchase timing does not belong to this project's package")
    confirmed_at = timing.confirmed_at
    if (
        confirmed_at is None
        or confirmed_at.utcoffset() is None
        or confirmed_at.astimezone(UTC).date() > as_of
    ):
        return None
    return timing


def _milestones(
    item: PackageAlertInput,
    *,
    tenant_id: UUID,
    project_id: UUID,
    as_of: date,
) -> tuple[PackageMilestone, ...]:
    timing = _current_confirmed_timing(
        item, tenant_id=tenant_id, project_id=project_id, as_of=as_of
    )
    anchors = confirmed_purchase_anchors(timing, verified_current_activity=item.current_activity)
    if anchors.execution_start is None:
        # A draft, a replaced activity or an unknown link must not keep old alerts alive.
        return ()

    package = item.row.package
    on_site = anchors.needed_on_site
    arrival_limit = (
        DeadlineValue(on_site.value, (on_site.evidence, anchors.execution_start.evidence))
        if on_site is not None
        else None
    )
    deadlines = {
        MilestoneKind.REQUEST_OFFERS: item.tender_deadlines.request_offers_by,
        MilestoneKind.AWARD: item.tender_deadlines.award_by,
        MilestoneKind.BUY_BEFORE: package.buy_by,
        MilestoneKind.ARRIVAL: arrival_limit,
    }
    results: list[PackageMilestone] = []
    for kind, deadline in deadlines.items():
        if deadline is None:
            continue
        update = item.updates.get(kind, MilestoneUpdate(DeadlineStatus.UNCONFIRMED))
        results.append(
            PackageMilestone(
                package_id=package.id,
                kind=kind,
                title=_TITLES[kind],
                linked_milestone=item.activity_name,
                deadline=deadline,
                lead_days=package.lead_days,
                critical=package.critical,
                manual_status=update.status,
                completed_on=update.completed_on,
                completion_comment=update.comment,
                purchase_evidenced=package.purchased,
                arrival=item.arrival,
            )
        )
    return tuple(results)


def project_package_alerts(
    inputs: Iterable[PackageAlertInput],
    *,
    tenant_id: UUID,
    project_id: UUID,
    as_of: date,
    policy: PurchasePolicy,
) -> tuple[PackageMilestoneAlert, ...]:
    """Rebuild from a single verified snapshot; keep alert keys across date edits."""
    return evaluate_package_milestone_alerts(
        (
            milestone
            for item in inputs
            for milestone in _milestones(
                item, tenant_id=tenant_id, project_id=project_id, as_of=as_of
            )
        ),
        as_of=as_of,
        policy=policy,
    )
