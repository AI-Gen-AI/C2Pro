"""D3: compare the two independent plan durations with exact approved references.

A value written for the plan cannot modify the approved reference. Callers
resolve approved evidence first, with no inference from a different node,
ancestor, revision, supplier date, or schedule activity.
"""

from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID

from src.procurement.domain.package_deadlines import (
    OnSiteDate,
    ProcurementDuration,
    ProcurementTimingOrigin,
)


@dataclass(frozen=True, slots=True)
class TimingNodeScope:
    tenant_id: UUID
    project_id: UUID
    baseline_id: UUID
    node_id: UUID


@dataclass(frozen=True, slots=True)
class NodePlanDurations:
    scope: TimingNodeScope
    delivery: ProcurementDuration | None = None
    execution: ProcurementDuration | None = None


@dataclass(frozen=True, slots=True)
class ApprovedNodeTiming:
    scope: TimingNodeScope
    delivery: ProcurementDuration | None = None
    execution: ProcurementDuration | None = None
    needed_on_site: OnSiteDate | None = None

    def __post_init__(self) -> None:
        for value in (self.delivery, self.execution, self.needed_on_site):
            if value is not None and value.evidence.origin is not ProcurementTimingOrigin.APPROVED_SOURCE:
                raise ValueError("A schedule reference must carry approved-source evidence")


class DurationComparisonState(StrEnum):
    NO_PLAN_VALUE = "no_plan_value"
    NO_APPROVED_REFERENCE = "no_approved_reference"
    REFERENCE_SCOPE_CHANGED = "reference_scope_changed"
    MATCH = "match"
    DIFFERS = "differs"


@dataclass(frozen=True, slots=True)
class DurationComparison:
    state: DurationComparisonState
    planned: ProcurementDuration | None = None
    approved: ProcurementDuration | None = None
    delta_calendar_days: int | None = None


@dataclass(frozen=True, slots=True)
class NodeTimingComparison:
    delivery: DurationComparison
    execution: DurationComparison
    needed_on_site: OnSiteDate | None


def _compare_duration(
    planned: ProcurementDuration | None, approved: ProcurementDuration | None, *, scope_changed: bool,
) -> DurationComparison:
    if scope_changed:
        return DurationComparison(DurationComparisonState.REFERENCE_SCOPE_CHANGED, planned)
    if planned is None:
        return DurationComparison(DurationComparisonState.NO_PLAN_VALUE, approved=approved)
    if approved is None:
        return DurationComparison(DurationComparisonState.NO_APPROVED_REFERENCE, planned)
    delta = planned.calendar_days - approved.calendar_days
    return DurationComparison(
        DurationComparisonState.DIFFERS if delta else DurationComparisonState.MATCH,
        planned, approved, delta,
    )


def compare_node_timing(plan: NodePlanDurations, reference: ApprovedNodeTiming | None) -> NodeTimingComparison:
    scope_changed = reference is not None and plan.scope != reference.scope
    comparable = None if scope_changed else reference
    return NodeTimingComparison(
        delivery=_compare_duration(plan.delivery, comparable.delivery if comparable else None, scope_changed=scope_changed),
        execution=_compare_duration(plan.execution, comparable.execution if comparable else None, scope_changed=scope_changed),
        needed_on_site=comparable.needed_on_site if comparable else None,
    )
