from dataclasses import replace
from datetime import UTC, date, datetime
from uuid import UUID

from src.procurement.domain.package_deadlines import (
    OnSiteDate,
    ProcurementDuration,
    ProcurementTimingOrigin,
    TimingEvidence,
)
from src.procurement.domain.plan_buy_by import (
    MixedRelationship,
    SubcontractPath,
    SupplyPath,
    confirmed_purchase_anchors,
    mixed_buy_by,
    subcontract_buy_by,
    supply_buy_by,
)
from src.procurement.domain.plan_timing_confirmation import (
    ApprovedActivity,
    PlanTimingValues,
    TimingScope,
    confirm_timing,
    edit_timing,
)

SCHEDULE = TimingEvidence(ProcurementTimingOrigin.APPROVED_SOURCE, "schedule:baseline:act-1")
SITE = TimingEvidence(ProcurementTimingOrigin.USER_CONFIRMED, "site-date:2")
DURATION = TimingEvidence(ProcurementTimingOrigin.USER_CONFIRMED, "durations:3")
RELATIONSHIP = TimingEvidence(ProcurementTimingOrigin.USER_CONFIRMED, "mixed-path:4")
ESTIMATE = TimingEvidence(ProcurementTimingOrigin.C2PRO_ESTIMATE, "estimate:1")

SUPPLY = SupplyPath(
    OnSiteDate(date(2027, 1, 20), SITE),
    ProcurementDuration(5, DURATION), ProcurementDuration(3, DURATION), ProcurementDuration(2, DURATION),
)
SUBCONTRACT = SubcontractPath(
    OnSiteDate(date(2027, 1, 22), SCHEDULE), ProcurementDuration(3, DURATION), ProcurementDuration(2, DURATION),
)


def test_each_package_uses_its_own_anchor_and_cycle_without_modifying_sources():
    supply = supply_buy_by(SUPPLY)
    subcontract = subcontract_buy_by(SUBCONTRACT)
    assert (supply.limit.value, supply.lead_days) == (date(2027, 1, 10), 10)
    assert (subcontract.limit.value, subcontract.lead_days) == (date(2027, 1, 17), 5)
    assert supply.limit.sources == (SITE, DURATION)
    assert subcontract.limit.sources == (SCHEDULE, DURATION)


def test_missing_or_estimated_terms_do_not_produce_a_verified_limit_and_zero_is_valid():
    assert supply_buy_by(replace(SUPPLY, transport=None)).missing_inputs == ("transport",)
    assert supply_buy_by(replace(SUPPLY, transport=ProcurementDuration(1, ESTIMATE))).limit is None
    assert supply_buy_by(replace(SUPPLY, transport=ProcurementDuration(0, DURATION))).lead_days == 7
    assert supply_buy_by(replace(SUPPLY, needed_on_site=OnSiteDate(date.min, SITE))).missing_inputs == (
        "buy_by_out_of_range",
    )


def test_independent_mixed_uses_earlier_limit_not_sum_but_requires_both_paths():
    result = mixed_buy_by(SUPPLY, SUBCONTRACT, relationship=MixedRelationship.INDEPENDENT, relationship_evidence=RELATIONSHIP)
    assert (result.limit.value, result.lead_days) == (date(2027, 1, 10), 10)
    assert result.limit.sources == (SITE, DURATION, SCHEDULE, RELATIONSHIP)
    missing = mixed_buy_by(
        SUPPLY, replace(SUBCONTRACT, mobilization=None), relationship=MixedRelationship.INDEPENDENT,
        relationship_evidence=RELATIONSHIP,
    )
    assert missing.limit is None and missing.missing_inputs == ("mobilization",)


def test_tied_limits_keep_the_date_but_not_an_invented_duration():
    tie = replace(SUBCONTRACT, execution_start=OnSiteDate(date(2027, 1, 15), SCHEDULE))
    result = mixed_buy_by(SUPPLY, tie, relationship=MixedRelationship.INDEPENDENT, relationship_evidence=RELATIONSHIP)
    assert result.limit.value == date(2027, 1, 10)
    assert result.lead_days is None and result.missing_inputs == ("unique_controlling_path_duration",)


def test_unknown_relationship_or_dependent_without_sequence_is_not_guessed():
    assert mixed_buy_by(SUPPLY, SUBCONTRACT, relationship=None, relationship_evidence=None).missing_inputs == (
        "verified_mixed_relationship",
    )
    assert mixed_buy_by(
        SUPPLY, SUBCONTRACT, relationship=MixedRelationship.DEPENDENT, relationship_evidence=RELATIONSHIP,
    ).missing_inputs == ("verified_mixed_sequence",)


def test_only_saved_confirmation_with_current_activity_can_supply_operative_anchors():
    scope = TimingScope(UUID(int=1), UUID(int=2), UUID(int=3))
    activity = ApprovedActivity(
        scope.tenant_id, scope.project_id, UUID(int=4), UUID(int=5), UUID(int=6), UUID(int=7), "ACT-1", "row:1",
        date(2027, 1, 23),
    )
    draft = edit_timing(
        scope=scope, previous=None, expected_version=0, approved_activity=activity,
        values=PlanTimingValues(required_on_site=date(2027, 1, 20)),
    )
    saved = confirm_timing(
        draft, expected_version=1, current_activity=activity, authorized_editor_id=UUID(int=8),
        confirmed_at=datetime(2026, 12, 26, tzinfo=UTC),
    )
    assert confirmed_purchase_anchors(draft, verified_current_activity=activity).needed_on_site is None
    assert confirmed_purchase_anchors(saved, verified_current_activity=None).execution_start is None
    assert confirmed_purchase_anchors(saved, verified_current_activity=replace(activity, locator="row:2")).execution_start is None
    anchors = confirmed_purchase_anchors(saved, verified_current_activity=activity)
    assert anchors.needed_on_site.value == date(2027, 1, 20)
    assert anchors.execution_start.value == date(2027, 1, 23)
