from dataclasses import replace
from datetime import UTC, date, datetime
from uuid import UUID

from src.procurement.domain.package_deadlines import (
    NotApplicable,
    OnSiteDate,
    ProcurementDuration,
    ProcurementTimingOrigin,
    TimingEvidence,
)
from src.procurement.domain.plan_buy_by import (
    MixedRelationship,
    SubcontractPath,
    SupplyPath,
    mixed_buy_by,
    persisted_purchase_anchors,
    subcontract_buy_by,
    supply_buy_by,
)
from src.procurement.domain.plan_timing_confirmation import ApprovedActivity, TimingScope

SCHEDULE = TimingEvidence(ProcurementTimingOrigin.APPROVED_SOURCE, "schedule:baseline:act-1")
SITE = TimingEvidence(ProcurementTimingOrigin.USER_CONFIRMED, "site-date:2")
DURATION = TimingEvidence(ProcurementTimingOrigin.USER_CONFIRMED, "durations:3")
RELATIONSHIP = TimingEvidence(ProcurementTimingOrigin.USER_CONFIRMED, "mixed-path:4")
ESTIMATE = TimingEvidence(ProcurementTimingOrigin.C2PRO_ESTIMATE, "estimate:1")
NOT_APPLICABLE = NotApplicable(TimingEvidence(ProcurementTimingOrigin.USER_CONFIRMED, "stage:no-aplica"))

# Las cuatro etapas guardadas más el ciclo de compra de D4: 5 + 3 + 3 + 2 + 2 = 15 días.
SUPPLY = SupplyPath(
    OnSiteDate(date(2027, 1, 20), SITE),
    ProcurementDuration(5, DURATION),
    ProcurementDuration(3, DURATION),
    ProcurementDuration(3, DURATION),
    ProcurementDuration(2, DURATION),
    ProcurementDuration(2, DURATION),
)
SUBCONTRACT = SubcontractPath(
    OnSiteDate(date(2027, 1, 22), SCHEDULE), ProcurementDuration(3, DURATION), ProcurementDuration(2, DURATION),
)


def test_each_package_uses_its_own_anchor_and_cycle_without_modifying_sources():
    supply = supply_buy_by(SUPPLY)
    subcontract = subcontract_buy_by(SUBCONTRACT)
    assert (supply.limit.value, supply.lead_days) == (date(2027, 1, 5), 15)
    assert (subcontract.limit.value, subcontract.lead_days) == (date(2027, 1, 17), 5)
    assert supply.limit.sources == (SITE, DURATION)
    assert subcontract.limit.sources == (SCHEDULE, DURATION)


def test_every_stored_stage_and_the_purchase_cycle_are_summed():
    # Quitar cualquier etapa guardada acorta el plazo: por eso se exige que consten todas.
    for field in ("fabrication", "inspection_or_fat", "transport", "customs", "purchase_cycle"):
        assert supply_buy_by(replace(SUPPLY, **{field: None})).missing_inputs == (field,)
    sin_aduanas = supply_buy_by(replace(SUPPLY, customs=NOT_APPLICABLE))
    assert sin_aduanas.lead_days == 13 and sin_aduanas.limit.value == date(2027, 1, 7)
    assert sin_aduanas.limit.sources == (SITE, DURATION, NOT_APPLICABLE.evidence)


def test_missing_or_estimated_terms_do_not_produce_a_verified_limit_and_zero_is_valid():
    assert supply_buy_by(replace(SUPPLY, transport=None)).missing_inputs == ("transport",)
    assert supply_buy_by(replace(SUPPLY, transport=ProcurementDuration(1, ESTIMATE))).limit is None
    # Un transporte a cero sigue siendo un dato, no un hueco: la suma baja a 12 (5+3+0+2+2).
    assert supply_buy_by(replace(SUPPLY, transport=ProcurementDuration(0, DURATION))).lead_days == 12
    assert supply_buy_by(replace(SUPPLY, needed_on_site=OnSiteDate(date.min, SITE))).missing_inputs == (
        "buy_by_out_of_range",
    )


def test_a_skipped_stage_with_estimated_evidence_is_not_verified():
    # «No aplica» no suma días, pero si su evidencia es una estimación de C2Pro no es un dato:
    # la etapa no puede viajar como fuente del límite.
    estimated_skip = NotApplicable(TimingEvidence(ProcurementTimingOrigin.C2PRO_ESTIMATE, "estimate:9"))
    result = supply_buy_by(replace(SUPPLY, customs=estimated_skip))
    assert result.limit is None and result.missing_inputs == ("customs",)
    # Con evidencia acreditada, la misma etapa se acepta y no cambia el plazo.
    result = supply_buy_by(replace(SUPPLY, customs=NOT_APPLICABLE))
    assert result.limit is not None and result.lead_days == 13  # 5+3+3+0+2


def test_independent_mixed_uses_earlier_limit_not_sum_but_requires_both_paths():
    result = mixed_buy_by(SUPPLY, SUBCONTRACT, relationship=MixedRelationship.INDEPENDENT, relationship_evidence=RELATIONSHIP)
    assert (result.limit.value, result.lead_days) == (date(2027, 1, 5), 15)
    assert result.limit.sources == (SITE, DURATION, SCHEDULE, RELATIONSHIP)
    missing = mixed_buy_by(
        SUPPLY, replace(SUBCONTRACT, mobilization=None), relationship=MixedRelationship.INDEPENDENT,
        relationship_evidence=RELATIONSHIP,
    )
    assert missing.limit is None and missing.missing_inputs == ("mobilization",)


def test_tied_limits_keep_the_date_but_not_an_invented_duration():
    tie = replace(SUBCONTRACT, execution_start=OnSiteDate(date(2027, 1, 10), SCHEDULE))
    result = mixed_buy_by(SUPPLY, tie, relationship=MixedRelationship.INDEPENDENT, relationship_evidence=RELATIONSHIP)
    assert result.limit.value == date(2027, 1, 5)
    assert result.lead_days is None and result.missing_inputs == ("unique_controlling_path_duration",)


def test_unknown_relationship_or_dependent_without_sequence_is_not_guessed():
    assert mixed_buy_by(SUPPLY, SUBCONTRACT, relationship=None, relationship_evidence=None).missing_inputs == (
        "verified_mixed_relationship",
    )
    assert mixed_buy_by(
        SUPPLY, SUBCONTRACT, relationship=MixedRelationship.DEPENDENT, relationship_evidence=RELATIONSHIP,
    ).missing_inputs == ("verified_mixed_sequence",)


def test_only_the_persisted_confirmation_with_current_activity_supplies_anchors():
    scope = TimingScope(UUID(int=1), UUID(int=2), UUID(int=3))
    activity = ApprovedActivity(
        scope.tenant_id, scope.project_id, UUID(int=4), UUID(int=5), UUID(int=6), UUID(int=7), "ACT-1", "row:1",
        date(2027, 1, 23),
    )
    confirmed_at = datetime(2026, 12, 26, tzinfo=UTC)
    common = {
        "scope": scope,
        "required_on_site": date(2027, 1, 20),
        "verified_current_activity": activity,
    }
    # Sin confirmación persistida no hay fechas operativas, aunque haya actividad aprobada.
    assert persisted_purchase_anchors(**common, timing_confirmed_at=None, timing_confirmed_by=UUID(int=8)).needed_on_site is None
    assert persisted_purchase_anchors(**common, timing_confirmed_at=confirmed_at, timing_confirmed_by=None).needed_on_site is None
    # Sin actividad aprobada vigente tampoco.
    assert persisted_purchase_anchors(
        scope=scope, required_on_site=date(2027, 1, 20), timing_confirmed_at=confirmed_at,
        timing_confirmed_by=UUID(int=8), verified_current_activity=None,
    ).execution_start is None
    # Y la actividad de otro proyecto no vale.
    other = replace(activity, project_id=UUID(int=9))
    assert persisted_purchase_anchors(
        scope=scope, required_on_site=date(2027, 1, 20), timing_confirmed_at=confirmed_at,
        timing_confirmed_by=UUID(int=8), verified_current_activity=other,
    ).needed_on_site is None
    anchors = persisted_purchase_anchors(**common, timing_confirmed_at=confirmed_at, timing_confirmed_by=UUID(int=8))
    assert anchors.needed_on_site.value == date(2027, 1, 20)
    assert anchors.needed_on_site.evidence.origin is ProcurementTimingOrigin.USER_CONFIRMED
    assert anchors.execution_start.value == date(2027, 1, 23)
    assert anchors.execution_start.evidence.origin is ProcurementTimingOrigin.APPROVED_SOURCE


def test_an_anchor_too_early_for_the_lead_time_fails_closed():
    from datetime import date as _date

    path = replace(SUPPLY, needed_on_site=OnSiteDate(_date.min, SITE))
    result = supply_buy_by(path)
    assert result.limit is None and result.missing_inputs == ("buy_by_out_of_range",)
