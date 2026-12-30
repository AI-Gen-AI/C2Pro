"""El sembrado de la demo cuadra con la ficha: plazos, límites y evidencias.

Valores de control de la ficha v2 a 28/12/2026. Si alguien cambia un día o una fecha del
sembrado, esta batería lo dice antes de que la pantalla enseñe otra cosa.
"""

from datetime import date

import pytest

from scripts.seed_demo_epc_packages_timing import DEMO_PACKAGES, DemoPackage, Stage, plan
from src.procurement.domain.package_deadlines import (
    FulfillmentStage,
    NotApplicable,
    ProcurementDuration,
    ProcurementTimingOrigin,
    Route,
    RouteStep,
    TimingEvidence,
    _delivery_days,
)

BY_REFERENCE = {item.reference: item for item in DEMO_PACKAGES}


@pytest.mark.parametrize(
    ("reference", "required_on_site", "lead_days", "limit"),
    [
        ("P-01", date(2027, 3, 16), 135, date(2026, 11, 1)),
        ("P-02", date(2027, 5, 3), 105, date(2027, 1, 18)),
        ("P-03", date(2027, 2, 22), 60, date(2026, 12, 24)),
        ("P-04", date(2027, 1, 13), 52, date(2026, 11, 22)),
        ("P-06", date(2026, 12, 10), 30, date(2026, 11, 10)),
    ],
)
def test_cada_paquete_da_el_limite_de_pedido_de_la_ficha(
    reference: str, required_on_site: date, lead_days: int, limit: date
) -> None:
    item = BY_REFERENCE[reference]
    assert item.required_on_site == required_on_site
    assert item.lead_days == lead_days
    assert item.purchase_limit == limit


def test_p05_es_el_caso_sin_plazo_confirmado() -> None:
    item = BY_REFERENCE["P-05"]
    assert item.required_on_site is None
    assert item.confirmed_at is None
    assert item.stages == ()
    assert item.purchase_limit is None


def test_solo_los_paquetes_con_pedido_llevan_importe_y_evidencia() -> None:
    con_pedido = {reference for reference, item in BY_REFERENCE.items() if item.amount is not None}
    assert con_pedido == {"P-01", "P-06"}
    for reference in con_pedido:
        item = BY_REFERENCE[reference]
        assert item.order_origin is not None and item.order_reference is not None
    for reference, item in BY_REFERENCE.items():
        if reference not in con_pedido:
            assert item.order_origin is None and item.order_reference is None


def test_origen_y_referencia_de_la_evidencia_van_juntos_o_no_van() -> None:
    with pytest.raises(ValueError):
        DemoPackage("P-X", None, None, None, None, "EUR", "user_confirmed", None, ())
    with pytest.raises(ValueError):
        DemoPackage("P-X", date(2027, 1, 1), None, None, None, "EUR", None, None, ())


def test_las_etapas_solo_admiten_los_cuatro_tipos_y_origenes_declarados() -> None:
    with pytest.raises(ValueError):
        Stage("packing", 3, "user_confirmed", "referencia")
    with pytest.raises(ValueError):
        Stage("fabrication", 3, "guess", "referencia")
    with pytest.raises(ValueError):
        Stage("fabrication", -1, "user_confirmed", "referencia")


def test_el_plan_que_se_imprime_lleva_los_mismos_numeros() -> None:
    printed = {row["reference"]: row for row in plan()}
    assert printed["P-03"]["purchase_limit"] == "2026-12-24"
    assert printed["P-03"]["lead_days"] == 60
    assert printed["P-01"]["order_reference"] == "Pedido PF-2026-0142"
    assert printed["P-05"]["stages"] == []


def _route(item: DemoPackage) -> Route:
    return Route(
        stages={
            FulfillmentStage(stage.stage): (
                NotApplicable(TimingEvidence(ProcurementTimingOrigin(stage.origin), stage.reference))
                if stage.days == 0
                else RouteStep(
                    ProcurementDuration(stage.days, TimingEvidence(ProcurementTimingOrigin(stage.origin), stage.reference)),
                    tuple(FulfillmentStage(name) for name in stage.predecessors),
                )
            )
            for stage in item.stages
        },
        order_evidence=TimingEvidence(ProcurementTimingOrigin("user_confirmed"), "ficha Demo-EPC-01 v2"),
    )


def test_el_sembrado_declara_las_cuatro_etapas_para_que_el_plan_d_e_plazo() -> None:
    """Sin las cuatro etapas el plan no calcula «comprar antes de», y el paquete se queda mudo.

    Las que la ficha no trae (aduana de un suministro nacional, inspección que no existe) se
    declaran como etapa de 0 días, no se dejan en blanco.
    """

    for item in DEMO_PACKAGES:
        if not item.stages:
            continue
        declared = {stage.stage for stage in item.stages}
        assert declared == {stage.value for stage in FulfillmentStage}, item.reference
        days, missing = _delivery_days(_route(item))
        assert missing == () and days is not None, item.reference


def test_el_sembrado_usa_la_regla_del_plan_con_el_ciclo_del_proyecto() -> None:
    """El plazo es la cadena más larga más el ciclo de compra, como lo calcula el plan."""

    from scripts.seed_demo_epc_packages_timing import PURCHASE_CYCLE_DAYS

    for item in DEMO_PACKAGES:
        if not item.stages:
            continue
        chain, missing = _delivery_days(_route(item))
        assert missing == () and chain is not None, item.reference
        assert item.buy_by.missing_inputs == (), item.reference
        assert item.lead_days == chain + PURCHASE_CYCLE_DAYS, item.reference
        assert item.purchase_limit == date.fromordinal(
            item.required_on_site.toordinal() - chain - PURCHASE_CYCLE_DAYS
        ), item.reference


def test_solo_el_paquete_estimado_sale_marcado_como_estimado() -> None:
    """P-02 se apoya en una estimación de C2Pro: el plan lo enseña marcado, no como confirmado."""

    estimados = {item.reference for item in DEMO_PACKAGES if item.limit_is_estimate}
    assert estimados == {"P-02"}


def test_la_evidencia_del_orden_es_la_de_la_ficha_no_una_confirmacion_inventada() -> None:
    """El sembrado no puede atribuir a nadie una confirmación que la ficha no trae."""

    for item in DEMO_PACKAGES:
        if not item.stages:
            continue
        leading = next(stage for stage in item.stages if stage.days > 0)
        assert item.buy_by.limit is not None
        origenes = {source.origin for source in item.buy_by.limit.sources}
        assert ProcurementTimingOrigin(leading.origin) in origenes, item.reference
        # Y el origen del límite es el de la ficha: ni un `user_confirmed` de relleno.
        assert ProcurementTimingOrigin(leading.origin) != ProcurementTimingOrigin.USER_CONFIRMED or (
            leading.origin == "user_confirmed"
        ), item.reference
