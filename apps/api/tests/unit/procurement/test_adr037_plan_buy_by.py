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

ORDER = TimingEvidence(ProcurementTimingOrigin.APPROVED_SOURCE, "route:order:1")
# Orden guardado: la inspección va en paralelo con la fabricación, el transporte tras
# fabricar y las aduanas tras el transporte. El ciclo de compra de D4 va delante de todo.
PREDECESSORS = {
    "fabrication": (),
    "inspection_or_fat": (),
    "transport": ("fabrication",),
    "customs": ("transport",),
}
# Cadena más larga: ciclo 2 + fabricación 5 + transporte 3 + aduanas 2 = 12 días.
SUPPLY = SupplyPath(
    OnSiteDate(date(2027, 1, 20), SITE),
    ProcurementDuration(5, DURATION),
    ProcurementDuration(3, DURATION),
    ProcurementDuration(3, DURATION),
    ProcurementDuration(2, DURATION),
    ProcurementDuration(2, DURATION),
    PREDECESSORS,
    ORDER,
)
SUBCONTRACT = SubcontractPath(
    OnSiteDate(date(2027, 1, 22), SCHEDULE), ProcurementDuration(3, DURATION), ProcurementDuration(2, DURATION),
)


def test_cada_paquete_usa_su_ancla_y_su_ciclo_sin_tocar_las_fuentes():
    supply = supply_buy_by(SUPPLY)
    subcontract = subcontract_buy_by(SUBCONTRACT)
    assert (supply.limit.value, supply.lead_days) == (date(2027, 1, 8), 12)
    assert (subcontract.limit.value, subcontract.lead_days) == (date(2027, 1, 17), 5)
    assert supply.limit.sources == (SITE, ORDER, DURATION)
    assert subcontract.limit.sources == (SCHEDULE, DURATION)


def test_la_cadena_mas_larga_manda_y_lo_paralelo_no_se_suma():
    # La inspección de 3 días va en paralelo: no alarga la cadena de 12.
    assert supply_buy_by(replace(SUPPLY, inspection_or_fat=ProcurementDuration(3, DURATION))).lead_days == 12
    # Con una inspección de 20 días sí manda ella: ciclo 2 + 20.
    assert supply_buy_by(replace(SUPPLY, inspection_or_fat=ProcurementDuration(20, DURATION))).lead_days == 22


def test_el_caso_del_orquestador_da_once_de_febrero():
    # En obra 01/06/2027, fabricación 60, inspección 10 en paralelo, transporte 20 tras
    # fabricar y ciclo 30: la cadena es 30+60+20 = 110 días, no la suma de todo (120).
    caso = SupplyPath(
        OnSiteDate(date(2027, 6, 1), SITE),
        ProcurementDuration(60, DURATION),
        ProcurementDuration(10, DURATION),
        ProcurementDuration(20, DURATION),
        NOT_APPLICABLE,
        ProcurementDuration(30, DURATION),
        {"fabrication": (), "inspection_or_fat": (), "transport": ("fabrication",)},
        ORDER,
    )
    result = supply_buy_by(caso)
    assert (result.limit.value, result.lead_days) == (date(2027, 2, 11), 110)


def test_sin_etapa_o_sin_orden_no_hay_plazo():
    for field in ("fabrication", "inspection_or_fat", "transport", "customs", "purchase_cycle"):
        assert supply_buy_by(replace(SUPPLY, **{field: None})).missing_inputs == (field,)
    # Sin predecesores guardados el orden se desconoce: se abstiene en vez de sumar en serie.
    sin_orden = supply_buy_by(replace(SUPPLY, predecessors=None))
    assert sin_orden.limit is None and "fabrication.predecessors" in sin_orden.missing_inputs
    assert supply_buy_by(replace(SUPPLY, order_evidence=None)).missing_inputs == ("delivery_order_evidence",)
    # Un ciclo en bucle se rechaza, no se cuelga.
    assert supply_buy_by(replace(SUPPLY, predecessors={"fabrication": ("transport",), "transport": ("fabrication",),
                                                      "inspection_or_fat": (), "customs": ()})).limit is None


def test_una_estimacion_da_plazo_pero_marcado_nunca_firme():
    estimado = supply_buy_by(replace(SUPPLY, transport=ProcurementDuration(1, ESTIMATE)))
    assert estimado.limit is not None and estimado.limit.is_estimate
    assert estimado.lead_days == 2 + 5 + 1 + 2
    # Una etapa «no aplica» con evidencia estimada tampoco acredita: sale marcada igual.
    estimada_sin_aplicar = supply_buy_by(
        replace(SUPPLY, customs=NotApplicable(TimingEvidence(ProcurementTimingOrigin.C2PRO_ESTIMATE, "estimate:9")))
    )
    assert estimada_sin_aplicar.limit is not None and estimada_sin_aplicar.limit.is_estimate
    # Y con evidencia acreditada el mismo cálculo sale firme.
    firme = supply_buy_by(replace(SUPPLY, customs=NOT_APPLICABLE))
    assert firme.limit is not None and not firme.limit.is_estimate


def test_una_etapa_a_cero_es_un_dato_y_una_fecha_imposible_no_revienta():
    assert supply_buy_by(replace(SUPPLY, transport=ProcurementDuration(0, DURATION))).lead_days == 2 + 5 + 0 + 2
    assert supply_buy_by(replace(SUPPLY, needed_on_site=OnSiteDate(date.min, SITE))).missing_inputs == (
        "buy_by_out_of_range",
    )


def test_mezcla_independiente_usa_el_limite_mas_temprano_y_exige_los_dos_caminos():
    result = mixed_buy_by(SUPPLY, SUBCONTRACT, relationship=MixedRelationship.INDEPENDENT, relationship_evidence=RELATIONSHIP)
    assert (result.limit.value, result.lead_days) == (date(2027, 1, 8), 12)
    assert result.limit.sources == (SITE, ORDER, DURATION, SCHEDULE, RELATIONSHIP)
    missing = mixed_buy_by(
        SUPPLY, replace(SUBCONTRACT, mobilization=None), relationship=MixedRelationship.INDEPENDENT,
        relationship_evidence=RELATIONSHIP,
    )
    assert missing.limit is None and missing.missing_inputs == ("mobilization",)


def test_empates_conservan_la_fecha_y_no_inventan_plazo():
    tie = replace(SUBCONTRACT, execution_start=OnSiteDate(date(2027, 1, 13), SCHEDULE))
    result = mixed_buy_by(SUPPLY, tie, relationship=MixedRelationship.INDEPENDENT, relationship_evidence=RELATIONSHIP)
    assert result.limit.value == date(2027, 1, 8)
    assert result.lead_days is None and result.missing_inputs == ("unique_controlling_path_duration",)


def test_sin_relacion_o_sin_secuencia_no_se_adivina():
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


def test_an_unknown_predecessor_abstains_instead_of_breaking_the_plan():
    """Un orden guardado con una etapa que no existe deja el paquete sin plazo, y nada más.

    Antes lanzaba `ValueError` fuera del `try` y tumbaba la lectura del plan entero con un 500.
    """

    broken = replace(SUPPLY, predecessors={**PREDECESSORS, "transport": ("packing",)})

    buy_by = supply_buy_by(broken)

    assert buy_by.limit is None
    assert "transport.predecessors" in buy_by.missing_inputs
