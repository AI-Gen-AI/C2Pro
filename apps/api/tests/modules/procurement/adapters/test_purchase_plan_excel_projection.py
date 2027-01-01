"""TS-JV1-PURCHASE-XLSX-002: project the JSON plan, never manufacture results."""

from datetime import date, datetime
from uuid import uuid4

from src.procurement.adapters.http.package_plan_router import ProcurementPlanView
from src.procurement.adapters.purchase_plan_excel_projection import map_purchase_plan_catalog
from src.procurement.domain.package_status_risk import PackageStatus


def _event(status: str, effective_on: str) -> dict:
    return {
        "id": uuid4(),
        "status": status,
        "effective_on": effective_on,
        "recorded_at": datetime.fromisoformat("2026-12-23T15:01:00+00:00"),
        "actor_id": uuid4(),
    }


def _package(reference: str) -> dict:
    return {
        "id": uuid4(),
        "reference": reference,
        "name": "Compra sintética",
        "wbs": {
            "node_id": uuid4(),
            "code": "1.2",
            "name": "Montaje sintético",
            "baseline_id": uuid4(),
            "baseline_no": 4,
        },
        "incoterm": None,
        "components": [],
        "wbs_history": [],
        "current_status": None,
        "status_history": [],
        "critical": False,
    }


def test_projection_preserves_received_order_and_absence_without_assessment() -> None:
    primary = _package("P-08")
    pending = _package("P-01")
    dated_events = [_event(status, "2026-12-20") for status in PackageStatus]
    primary.update(
        {
            "current_status": dated_events[-1],
            "status_history": dated_events,
            "incoterm": {"code": "FCA", "place": "Puerto sintético"},
            "components": [
                {
                    "id": uuid4(),
                    "reference": code,
                    "name": "Componente sintético",
                    "strategy": strategy,
                }
                for code, strategy in (
                    ("C-02", "own_supply"),
                    ("C-01", "subcontract_with_supply"),
                    ("C-03", "subcontract_installation_only"),
                )
            ],
        }
    )
    plan = ProcurementPlanView.model_validate(
        {"project_id": uuid4(), "as_of": "2026-12-23", "packages": [primary, pending],
         "deadlines": [], "coverage": []}
    )
    rows = map_purchase_plan_catalog(plan)
    assert rows.as_of == date(2026, 12, 23)
    assert [row.reference for row in rows.packages] == ["P-08", "P-01"]
    assert (rows.packages[0].status, rows.packages[0].incoterm) == (
        "Recibido en obra",
        "FCA · Puerto sintético",
    )
    assert (rows.packages[1].status, rows.packages[1].incoterm) == ("Sin estado registrado", None)
    assert (
        rows.packages[0].wbs_code,
        rows.packages[0].wbs_name,
        rows.packages[0].approved_baseline,
    ) == ("1.2", "Montaje sintético", "Línea base 4")
    assert rows.packages[0].schedule_activity is None
    assert [(row.reference, row.strategy) for row in rows.components] == [
        ("C-02", "Suministro propio"),
        ("C-01", "Subcontrata con suministro"),
        ("C-03", "Subcontrata solo montaje"),
    ]
    assert all(
        row.amount is None and row.quantity is None and row.budget_reference is None
        for row in rows.components
    )
    assert [row.status for row in rows.history] == [
        "Pendiente de pedir ofertas",
        "En ofertas",
        "Adjudicado",
        "Pedido emitido",
        "En fabricación",
        "En tránsito",
        "Recibido en obra",
    ]
    assert all(
        row.package_reference == "P-08" and row.date == date(2026, 12, 20) for row in rows.history
    )
    assert not any(hasattr(rows, value) for value in ("deadlines", "alerts", "indicator"))


def test_empty_actual_plan_has_no_catalog_rows() -> None:
    rows = map_purchase_plan_catalog(
        ProcurementPlanView(project_id=uuid4(), as_of=date(2026, 12, 23), packages=[], deadlines=[], coverage=[])
    )
    assert rows.packages == rows.components == rows.history == ()
