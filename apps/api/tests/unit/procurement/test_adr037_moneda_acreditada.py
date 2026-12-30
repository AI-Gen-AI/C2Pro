"""G5, 28/12 17:17: una moneda ausente no se supone. Se acredita o el importe queda «sin dato»."""

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID

from src.procurement.adapters.http import package_plan_router as plan

D = Decimal
PROJECT = UUID(int=1)
NODE = UUID(int=20)
OTHER_NODE = UUID(int=21)
BASELINE = UUID(int=30)
RECORDED_AT = datetime(2026, 12, 28, 3, 0, tzinfo=UTC)


def _package(package: UUID, reference: str, node: UUID, code: str) -> dict[str, object]:
    return {
        "id": package,
        "reference": reference,
        "name": reference,
        "incoterm_code": None,
        "incoterm_place": None,
        "wbs_node_id": node,
        "wbs_code": code,
        "wbs_name": code,
        "baseline_id": BASELINE,
        "baseline_no": 1,
        "components": [],
        "wbs_history": [],
        "status_history": [],
        "required_on_site": None,
        "timing_confirmed_at": None,
        "timing_confirmed_by": None,
        "route_order_evidence_origin": None,
        "route_order_evidence_ref": None,
        "lead_days": None,
        "critical": False,
    }


def _snapshot(*packages: dict[str, object], nodes: tuple[UUID, ...] = (NODE,)) -> dict[str, object]:
    return {
        "packages": list(packages),
        "nodes": [
            {
                "node_id": str(node),
                "parent_id": None,
                "code": f"3.{index + 2}",
                "name": f"Nodo {index + 2}",
                "sort_order": index,
            }
            for index, node in enumerate(nodes)
        ],
    }


EUR_ROWS = [
    ("contracted", "3.2", D("100.00"), None, "EUR"),
    ("cost_baseline", "3.2.1", D("70.00"), "3.2", "EUR"),
]


def test_el_plan_no_supone_eur_cuando_el_paquete_no_la_declara():
    package = UUID(int=10)
    snapshot = _snapshot(_package(package, "C-1", NODE, "3.2"))
    view = plan._project_plan(
        snapshot,
        project_id=PROJECT,
        as_of=date(2027, 1, 25),
        costs={package: {"amount": D("90.00"), "currency": None, "rows": EUR_ROWS}},
    )
    [costs] = view.package_costs
    assert costs.currency == ""
    assert costs.contracted is None
    assert costs.forecast is None
    assert costs.margin_vs_contracted is None
    [node] = view.node_costs
    assert node.currency == ""
    assert node.contracted is None and node.forecast is None


def test_sin_fila_de_coste_el_paquete_tampoco_hereda_eur():
    package = UUID(int=10)
    snapshot = _snapshot(_package(package, "C-1", NODE, "3.2"))
    view = plan._project_plan(
        snapshot, project_id=PROJECT, as_of=date(2027, 1, 25), costs={},
    )
    [costs] = view.package_costs
    assert costs.currency == ""
    assert costs.purchased is None and costs.contracted is None and costs.forecast is None


def test_un_nodo_con_dos_monedas_no_suma_y_queda_sin_dato():
    eur, usd = UUID(int=10), UUID(int=11)
    snapshot = _snapshot(
        _package(eur, "C-1", NODE, "3.2"), _package(usd, "C-2", NODE, "3.2"),
    )
    view = plan._project_plan(
        snapshot,
        project_id=PROJECT,
        as_of=date(2027, 1, 25),
        costs={
            eur: {"amount": D("90.00"), "currency": "EUR", "rows": EUR_ROWS},
            usd: {"amount": D("50.00"), "currency": "USD",
                  "rows": [("contracted", "3.3", D("50.00"), None, "USD")]},
        },
    )
    by_package = {costs.package_id: costs for costs in view.package_costs}
    assert by_package[eur].contracted == D("100.00")
    assert by_package[usd].contracted == D("50.00")
    [node] = view.node_costs
    assert node.node_id == NODE
    assert node.contracted is None and node.forecast is None and node.purchased is None


def test_un_nodo_con_dos_paquetes_en_la_misma_moneda_si_suma():
    first, second = UUID(int=10), UUID(int=11)
    snapshot = _snapshot(
        _package(first, "C-1", NODE, "3.2"), _package(second, "C-2", NODE, "3.2"),
    )
    view = plan._project_plan(
        snapshot,
        project_id=PROJECT,
        as_of=date(2027, 1, 25),
        costs={
            first: {"amount": D("90.00"), "currency": "EUR", "rows": EUR_ROWS},
            second: {"amount": D("10.00"), "currency": "EUR",
                     "rows": [("contracted", "3.3", D("50.00"), None, "EUR")]},
        },
    )
    [node] = view.node_costs
    assert node.currency == "EUR"
    assert node.contracted == D("150.00")
    assert node.purchased == D("100.00")


def test_el_detalle_de_costes_sin_fila_no_inventa_moneda_ni_importes():
    detail = plan._costs_detail(None)
    assert detail.currency == ""
    assert detail.contracted is None and detail.forecast is None and detail.purchased is None
    assert detail.lines == []


def test_el_detalle_de_costes_con_moneda_ausente_se_abstiene_aunque_las_lineas_esten_en_eur():
    detail = plan._costs_detail({"amount": D("90.00"), "currency": None, "rows": EUR_ROWS})
    assert detail.currency == ""
    assert detail.contracted is None and detail.forecast is None
    assert [line.item_code for line in detail.lines] == ["3.2.1"]


def test_el_detalle_de_costes_con_moneda_declarada_calcula():
    detail = plan._costs_detail({"amount": D("90.00"), "currency": "EUR", "rows": EUR_ROWS})
    assert detail.currency == "EUR"
    assert detail.contracted == D("100.00")
    assert detail.forecast == D("70.00")
    assert detail.purchased == D("90.00")


def test_la_linea_de_coste_lleva_su_propia_moneda_aunque_el_paquete_este_en_eur():
    rows = [
        ("contracted", "3.2", D("100.00"), None, "EUR"),
        ("cost_baseline", "3.2.1", D("70.00"), "3.2", "USD"),
    ]
    detail = plan._costs_detail({"amount": None, "currency": "EUR", "rows": rows})
    [line] = detail.lines
    assert line.currency == "USD"
    # Y el resumen que depende de esa linea no se calcula con la moneda del paquete.
    assert detail.contracted is None and detail.forecast is None


def test_la_linea_sin_moneda_no_hereda_la_del_paquete():
    rows = [
        ("contracted", "3.2", D("100.00"), None, "EUR"),
        ("cost_baseline", "3.2.1", D("70.00"), "3.2", None),
    ]
    detail = plan._costs_detail({"amount": None, "currency": "EUR", "rows": rows})
    [line] = detail.lines
    assert line.currency is None
