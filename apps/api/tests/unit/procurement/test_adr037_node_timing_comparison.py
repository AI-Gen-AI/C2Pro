from dataclasses import replace
from datetime import date
from uuid import uuid4

import pytest

from src.procurement.domain.node_timing_comparison import (
    ApprovedNodeTiming,
    DurationComparisonState,
    NodePlanDurations,
    TimingNodeScope,
    compare_node_timing,
)
from src.procurement.domain.package_deadlines import (
    OnSiteDate,
    ProcurementDuration,
    ProcurementTimingOrigin,
    TimingEvidence,
)

APPROVED = TimingEvidence(ProcurementTimingOrigin.APPROVED_SOURCE, "revisión aprobada, fila 13")
EDITOR = TimingEvidence(ProcurementTimingOrigin.USER_CONFIRMED, "revisión manual del plazo en el plan")
ESTIMATE = TimingEvidence(ProcurementTimingOrigin.C2PRO_ESTIMATE, "estimación con evidencia del plan")
SCOPE = TimingNodeScope(*(uuid4() for _ in range(4)))
NEEDED = OnSiteDate(date(2027, 1, 8), APPROVED)


def test_compares_delivery_and_execution_independently_and_keeps_both_sources():
    plan = NodePlanDurations(SCOPE, ProcurementDuration(6, EDITOR), ProcurementDuration(4, ESTIMATE))
    source = ApprovedNodeTiming(SCOPE, ProcurementDuration(10, APPROVED), ProcurementDuration(3, APPROVED), NEEDED)
    result = compare_node_timing(plan, source)
    assert result.delivery.state is DurationComparisonState.DIFFERS
    assert result.execution.state is DurationComparisonState.DIFFERS
    assert result.delivery.delta_calendar_days == -4 and result.execution.delta_calendar_days == 1
    assert (result.delivery.planned, result.delivery.approved) == (plan.delivery, source.delivery)
    assert (result.execution.planned, result.execution.approved) == (plan.execution, source.execution)
    assert result.needed_on_site == NEEDED
    assert source.delivery == ProcurementDuration(10, APPROVED)


def test_missing_execution_does_not_use_delivery_or_need_as_a_reference():
    plan = NodePlanDurations(SCOPE, ProcurementDuration(0, EDITOR), ProcurementDuration(7, EDITOR))
    source = ApprovedNodeTiming(SCOPE, ProcurementDuration(0, APPROVED), needed_on_site=NEEDED)
    result = compare_node_timing(plan, source)
    assert result.delivery.state is DurationComparisonState.MATCH and result.delivery.delta_calendar_days == 0
    assert result.execution.state is DurationComparisonState.NO_APPROVED_REFERENCE
    assert result.execution.approved is None and result.execution.delta_calendar_days is None
    assert result.needed_on_site == NEEDED


def test_missing_plan_value_is_not_filled_from_the_reference():
    source = ApprovedNodeTiming(SCOPE, execution=ProcurementDuration(7, APPROVED))
    result = compare_node_timing(NodePlanDurations(SCOPE), source)
    assert result.delivery.state is DurationComparisonState.NO_PLAN_VALUE
    assert result.execution.state is DurationComparisonState.NO_PLAN_VALUE
    assert result.execution.planned is None
    assert result.execution.approved == source.execution
    assert compare_node_timing(NodePlanDurations(SCOPE), None).needed_on_site is None


@pytest.mark.parametrize("field", ["tenant_id", "project_id", "baseline_id", "node_id"])
def test_reference_scope_mismatch_does_not_expose_unrelated_comparison(field):
    plan = NodePlanDurations(SCOPE, ProcurementDuration(6, EDITOR))
    source = ApprovedNodeTiming(replace(SCOPE, **{field: uuid4()}), ProcurementDuration(10, APPROVED),
                                ProcurementDuration(3, APPROVED), NEEDED)
    result = compare_node_timing(plan, source)
    assert result.delivery.state is result.execution.state is DurationComparisonState.REFERENCE_SCOPE_CHANGED
    assert result.delivery.planned == plan.delivery and result.execution.planned is None
    assert (result.delivery.approved, result.execution.approved, result.needed_on_site) == (None, None, None)


def test_estimate_or_supplier_date_cannot_be_approved_schedule_input():
    with pytest.raises(ValueError, match="approved-source"):
        ApprovedNodeTiming(SCOPE, delivery=ProcurementDuration(10, ESTIMATE))
    with pytest.raises(ValueError, match="approved-source"):
        ApprovedNodeTiming(SCOPE, needed_on_site=OnSiteDate(NEEDED.value, TimingEvidence(
            ProcurementTimingOrigin.SUPPLIER_CONFIRMED, "aviso sintético del proveedor",
        )))
