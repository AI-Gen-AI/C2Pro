"""TS-JV1-PURCHASE-XLSX-001: presentation-only rendering of approved purchase-plan views."""

from datetime import date
from decimal import Decimal
from io import BytesIO

import openpyxl
import pytest

from src.procurement.adapters import purchase_plan_excel
from src.procurement.adapters.purchase_plan_excel import (
    AlertRow,
    ComponentRow,
    DeadlineRow,
    PackageRow,
    PurchasePlanExport,
    StatusRow,
    build_purchase_plan_excel,
)


def _export() -> PurchasePlanExport:
    return PurchasePlanExport(
        title="Ampliación sintética",
        as_of=date(2026, 12, 23),
        packages=(
            PackageRow(
                "C-007",
                "=Equipo de ejemplo",
                "1.02",
                "Montaje principal",
                "Línea base 4",
                "En ofertas",
                "FCA",
                "Actividad A-18",
            ),
        ),
        deadlines=(
            DeadlineRow(
                "C-007",
                "Llegada a obra",
                "Estimada",
                date(2027, 2, 8),
                "Previsión del plan",
                "Actividad A-18",
            ),
            DeadlineRow("C-007", "FAT", "No aplica", None, None, None),
            DeadlineRow("C-007", "Aduanas", "Sin datos", None, None, None),
            DeadlineRow("C-007", "Transporte", "Confirmado", 12, "Proveedor", None),
        ),
        components=(
            ComponentRow(
                "C-007",
                "L-001",
                "Suministro",
                "Suministro propio",
                "Presupuesto v3 · Mediciones!12",
                Decimal("1.25"),
                "t",
                Decimal("3456.78"),
                "EUR",
            ),
            ComponentRow(
                "C-007",
                "L-002",
                "Montaje",
                "Subcontrata solo montaje",
                None,
                None,
                None,
                None,
                None,
            ),
        ),
        history=(
            StatusRow("C-007", "Pendiente de pedir ofertas", date(2026, 12, 19)),
            StatusRow("C-007", "En ofertas", date(2026, 12, 22)),
        ),
        alerts=(
            AlertRow(
                "C-007",
                "Ofertas vencidas",
                "Abierta",
                "@Seguir con proveedor",
                "Hito 4 · Puesta en servicio",
            ),
        ),
        indicator="1 de 4 paquetes evaluables van en plazo; 2 sin datos suficientes",
    )


def test_export_preserves_display_values_and_normalizes_child_sheets() -> None:
    book = openpyxl.load_workbook(BytesIO(build_purchase_plan_excel(_export())))
    assert book.sheetnames == ["Paquetes", "Plazos", "Componentes", "Historial", "Alertas"]
    packages = book["Paquetes"]
    assert packages["A1"].value == "Plan de compras · Ampliación sintética"
    assert packages["B4"].value.date() == date(2026, 12, 23)
    assert "2 sin datos" in packages["A5"].value
    values = tuple(c.value for c in packages[7])
    assert values == (
        "C-007",
        "=Equipo de ejemplo",
        "1.02",
        "Montaje principal",
        "Línea base 4",
        "En ofertas",
        "FCA",
        "Actividad A-18",
    )
    assert packages["B7"].data_type == "s"
    assert book["Plazos"]["D7"].value.date() == date(2027, 2, 8)
    assert book["Plazos"]["D7"].number_format == "dd/mm/yyyy"
    assert [(book["Plazos"][f"C{n}"].value, book["Plazos"][f"D{n}"].value) for n in (8, 9)] == [
        ("No aplica", None),
        ("Sin datos", None),
    ]
    assert book["Plazos"]["D10"].value == 12
    components = book["Componentes"]
    assert [components[f"A{n}"].value for n in (7, 8)] == ["C-007", "C-007"]
    assert components["H7"].value == 3456.78
    assert components["H8"].value is None
    assert book["Historial"]["C7"].value.date() == date(2026, 12, 19)
    assert book["Alertas"]["D7"].value == "@Seguir con proveedor"
    assert book["Alertas"]["D7"].data_type == "s"
    for sheet in book:
        assert sheet.freeze_panes == "B7"
        assert sheet.auto_filter.ref is not None and sheet.auto_filter.ref.startswith("A6:")
        assert all(cell.data_type != "f" for row in sheet for cell in row)


def test_empty_snapshot_has_headers_and_no_fictional_rows() -> None:
    export = PurchasePlanExport(title="Vacío", as_of=date(2026, 12, 23))
    book = openpyxl.load_workbook(BytesIO(build_purchase_plan_excel(export)))
    assert all(sheet.max_row == 6 for sheet in book)
    assert "sin" in book["Paquetes"]["A5"].value.lower()


@pytest.mark.parametrize("reference", ["=literal", "+literal", "-literal", "@literal", "#N/A"])
def test_text_values_are_written_without_formula_error_or_hyperlink_types(reference: str) -> None:
    export = PurchasePlanExport(
        title="A",
        as_of=date(2026, 12, 23),
        packages=(PackageRow(reference, "C", "010", "N", "B", "S", None, None),),
    )
    book = openpyxl.load_workbook(BytesIO(build_purchase_plan_excel(export)))
    cell = book["Paquetes"]["A7"]
    assert (cell.value, cell.data_type, cell.hyperlink) == (reference, "s", None)


def test_rejects_cell_text_too_large_instead_of_silently_truncating() -> None:
    export = PurchasePlanExport(title="x" * 32_768, as_of=date(2026, 12, 23))
    with pytest.raises(ValueError, match="límite de una celda"):
        build_purchase_plan_excel(export)


def test_rejects_sheet_too_large_instead_of_omitting_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(purchase_plan_excel, "_MAX_SHEET_ROWS", 6)
    with pytest.raises(ValueError, match="límite de filas"):
        build_purchase_plan_excel(_export())
