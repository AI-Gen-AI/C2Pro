"""El plan de compras lee paquetes, WBS e importes en una sola consulta.

Los importes ya no salen de una segunda lectura: entran en el mismo snapshot que los
paquetes y el árbol aprobado, para que una escritura concurrente no deje una vista mixta.
"""

from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID

import pytest

from src.procurement.adapters.http import package_plan_router as plan
from src.procurement.adapters.persistence.package_plan_repository import _cost_map

D = Decimal
PROJECT = UUID(int=1)
PACKAGE = UUID(int=10)
NODE = UUID(int=20)
BASELINE = UUID(int=30)


def _package_row() -> dict[str, object]:
    return {
        "id": PACKAGE, "reference": "BUY-01", "name": "Piping", "incoterm_code": None,
        "incoterm_place": None, "wbs_node_id": NODE, "wbs_code": "3.2", "wbs_name": "Montaje",
        "baseline_id": BASELINE, "baseline_no": 1, "components": [], "wbs_history": [],
        "status_history": [], "required_on_site": None, "timing_confirmed_at": None,
        "timing_confirmed_by": None, "route_order_evidence_origin": None,
        "route_order_evidence_ref": None, "lead_days": None, "critical": False,
    }


def _snapshot(*, costs: dict[UUID, dict[str, object]]) -> dict[str, object]:
    return {
        "packages": [_package_row()],
        "nodes": [{"node_id": str(NODE), "parent_id": None, "code": "3.2", "name": "Montaje", "sort_order": 1}],
        "costs": costs,
    }


def _cost_entry() -> dict[str, object]:
    return {
        "amount": D("950.00"),
        "currency": "EUR",
        "rows": [
            ("contracted", "3.2", D("1000.00"), None, "EUR"),
            ("cost_baseline", "3.2.1", D("800.00"), "3.2", "EUR"),
        ],
    }


@pytest.mark.asyncio
async def test_el_plan_no_hace_una_segunda_lectura_de_importes():
    repo = SimpleNamespace(
        read_plan_snapshot=AsyncMock(return_value=_snapshot(costs={PACKAGE: _cost_entry()})),
        read_cost_rows=AsyncMock(side_effect=AssertionError("el plan no lee los importes aparte")),
    )

    view = await plan.read_procurement_plan(project_id=PROJECT, repo=repo)

    assert [(row.package_id, row.contracted, row.forecast, row.purchased, row.margin_vs_contracted)
            for row in view.package_costs] == [(PACKAGE, D("1000.00"), D("800.00"), D("950.00"), D("50.00"))]
    assert [row.contracted for row in view.node_costs] == [D("1000.00")]
    repo.read_cost_rows.assert_not_awaited()


def test_el_mapa_de_importes_sale_igual_del_sql_y_del_jsonb_del_plan():
    sql_rows = [
        {"package_id": PACKAGE, "package_amount": D("950.00"), "package_currency": "EUR",
         "role": "contracted", "item_code": "3.2", "line_amount": D("1000.00"),
         "parent_item_code": None, "line_currency": "EUR"},
        {"package_id": PACKAGE, "package_amount": D("950.00"), "package_currency": "EUR",
         "role": "cost_baseline", "item_code": "3.2.1", "line_amount": D("800.00"),
         "parent_item_code": "3.2", "line_currency": "EUR"},
        {"package_id": PACKAGE, "package_amount": D("950.00"), "package_currency": "EUR",
         "role": None, "item_code": None, "line_amount": None,
         "parent_item_code": None, "line_currency": None},
    ]
    # El jsonb del plan llega con los identificadores y los importes en texto.
    jsonb_rows = [
        {**row, "package_id": str(PACKAGE), "package_amount": "950.00",
         "line_amount": None if row["line_amount"] is None else str(row["line_amount"])}
        for row in sql_rows
    ]

    assert _cost_map(sql_rows) == _cost_map(jsonb_rows) == {PACKAGE: _cost_entry()}
