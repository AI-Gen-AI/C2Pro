"""El sembrado de la demo cuadra con la ficha: plazos, límites y evidencias.

Valores de control de la ficha v2 a 28/12/2026. Si alguien cambia un día o una fecha del
sembrado, esta batería lo dice antes de que la pantalla enseñe otra cosa.
"""

from datetime import date

import pytest

from scripts.seed_demo_epc_packages_timing import DEMO_PACKAGES, DemoPackage, Stage, plan

BY_REFERENCE = {item.reference: item for item in DEMO_PACKAGES}


@pytest.mark.parametrize(
    ("reference", "required_on_site", "lead_days", "limit"),
    [
        ("P-01", date(2027, 3, 16), 120, date(2026, 11, 16)),
        ("P-02", date(2027, 5, 3), 90, date(2027, 2, 2)),
        ("P-03", date(2027, 2, 22), 45, date(2027, 1, 8)),
        ("P-04", date(2027, 1, 13), 37, date(2026, 12, 7)),
        ("P-06", date(2026, 12, 10), 15, date(2026, 11, 25)),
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
    assert printed["P-03"]["purchase_limit"] == "2027-01-08"
    assert printed["P-03"]["lead_days"] == 45
    assert printed["P-01"]["order_reference"] == "Pedido PF-2026-0142"
    assert printed["P-05"]["stages"] == []
