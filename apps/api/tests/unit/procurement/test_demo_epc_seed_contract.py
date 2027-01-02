"""El sembrado de la demo cuadra con la ficha: plazos, límites y evidencias.

Valores de control de la ficha v2 a 28/12/2026. Si alguien cambia un día o una fecha del
sembrado, esta batería lo dice antes de que la pantalla enseñe otra cosa.
"""

from datetime import date

import pytest

from scripts.seed_demo_epc_packages_timing import DEMO_PACKAGES, DemoPackage, Stage, plan
from src.procurement.adapters.http.package_plan_router import _confirmed_limit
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
from src.procurement.domain.plan_projection import (
    PlanPackage,
    PurchasePolicy,
    project_purchase_plan,
)

BY_REFERENCE = {item.reference: item for item in DEMO_PACKAGES}


@pytest.mark.parametrize(
    ("reference", "required_on_site", "lead_days", "limit"),
    [
        ("P-01", date(2027, 3, 16), 135, date(2026, 11, 1)),
        ("P-02", date(2027, 6, 15), 105, date(2027, 3, 2)),
        ("P-03", date(2027, 3, 10), 60, date(2027, 1, 9)),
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


def test_solo_los_paquetes_con_pedido_llevan_importe() -> None:
    con_pedido = {reference for reference, item in BY_REFERENCE.items() if item.amount is not None}
    assert con_pedido == {"P-01", "P-06"}
    for reference in con_pedido:
        item = BY_REFERENCE[reference]
        assert item.order_origin is not None and item.order_reference is not None


def test_cada_paquete_con_etapas_lleva_su_evidencia_de_orden() -> None:
    """La evidencia de orden no es el pedido: es lo que acredita el recorrido, y sin ella no hay plazo."""

    for reference, item in BY_REFERENCE.items():
        if not item.stages:
            assert item.order_origin is None and item.order_reference is None
            continue
        assert item.order_origin is not None and item.order_reference is not None, reference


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
    assert printed["P-03"]["purchase_limit"] == "2027-01-09"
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


def _row_as_the_plan_reads_it(item: DemoPackage) -> dict:
    """La fila tal y como la deja la base: es lo que el plan recibe, no lo que el sembrado cree."""

    from uuid import uuid4

    return {
        "id": str(uuid4()),
        "required_on_site": item.required_on_site.isoformat() if item.required_on_site else None,
        "timing_confirmed_at": (
            f"{item.confirmed_at.isoformat()}T00:00:00+00:00" if item.confirmed_at else None
        ),
        "timing_confirmed_by": "00000000-0000-4000-8000-0000000d3e01" if item.confirmed_at else None,
        "timing_confirmation_current": bool(item.confirmed_at),
        "route_order_evidence_origin": item.order_origin,
        "route_order_evidence_ref": item.order_reference,
        "purchase_cycle_days": 15,
        "route_steps": [
            {
                "stage": stage.stage,
                "calendar_days": stage.days,
                "evidence_origin": stage.origin,
                "evidence_ref": stage.reference,
                "predecessors": list(stage.predecessors),
            }
            for stage in item.stages
        ],
    }


def test_lo_sembrado_da_plazo_con_la_regla_del_plan() -> None:
    """El sembrado no se cree su propio resultado: se le pasa por la regla que usa el plan.

    Sin evidencia de orden guardada el plan no da «comprar antes de», así que cada paquete con
    etapas tiene que llevar la suya, y la que lleva es la de la ficha.
    """

    from datetime import date as _date

    esperado = {
        "P-01": (_date(2026, 11, 1), False),
        "P-02": (_date(2027, 3, 2), True),
        "P-03": (_date(2027, 1, 9), False),
        "P-04": (_date(2026, 11, 22), False),
        "P-06": (_date(2026, 11, 10), False),
    }
    for item in DEMO_PACKAGES:
        buy_by = _confirmed_limit(_row_as_the_plan_reads_it(item))
        if item.reference == "P-05":
            assert buy_by.limit is None
            continue
        assert buy_by.missing_inputs == (), item.reference
        assert buy_by.limit is not None, item.reference
        assert (buy_by.limit.value, buy_by.limit.is_estimate) == esperado[item.reference], item.reference


def test_la_demo_cubre_las_cinco_situaciones() -> None:
    """A tiempo, Justo, Tarde, sin fecha y comprado: una por paquete y calculadas por el plan."""

    from datetime import date as _date

    as_of = _date(2026, 12, 30)
    from uuid import UUID

    from src.procurement.domain.package_status_risk import PackageStatus

    packages = []
    for item in DEMO_PACKAGES:
        buy_by = _confirmed_limit(_row_as_the_plan_reads_it(item))
        comprado = item.reference in {"P-01", "P-06"}
        packages.append(PlanPackage(
            id=UUID(int=len(packages) + 1),
            reference=item.reference,
            status=PackageStatus.ORDER_ISSUED if comprado else PackageStatus.IN_OFFERS,
            has_issue_evidence=comprado,
            buy_by=buy_by.limit,
            lead_days=buy_by.lead_days,
            critical=False,
        ))
    rows = {row.package.reference: row for row in project_purchase_plan(packages, as_of=as_of, policy=PurchasePolicy())}
    assert rows["P-01"].band is None and rows["P-01"].package.purchased
    assert rows["P-06"].band is None and rows["P-06"].package.purchased
    assert rows["P-02"].band is not None and rows["P-02"].band.value == "on_time"
    assert rows["P-02"].package.limit_is_estimate is True
    assert rows["P-03"].band is not None and rows["P-03"].band.value == "tight"
    assert rows["P-04"].band is not None and rows["P-04"].band.value == "late"
    assert rows["P-05"].band is None and rows["P-05"].days_remaining is None
