"""TS-JV1-PURCHASE-XLSX-001: XLSX view of a scoped purchase-plan projection.

Only presentation values belong here. The adapter does not fetch records, derive dates or status,
resolve WBS links, or evaluate the indicator. Its caller must supply the same authorized projection
as the plan. Package references join the sheets without repeating component amounts or status history.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import astuple, dataclass
from datetime import date
from decimal import Decimal
from io import BytesIO
from math import ceil

from openpyxl import Workbook
from openpyxl.cell import Cell
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet


@dataclass(frozen=True, slots=True)
class PackageRow:
    reference: str
    name: str
    wbs_code: str
    wbs_name: str
    approved_baseline: str
    status: str
    incoterm: str | None
    schedule_activity: str | None


@dataclass(frozen=True, slots=True)
class DeadlineRow:
    package_reference: str
    milestone: str
    status: str
    value: date | int | None
    source: str | None
    approved_reference: str | None


@dataclass(frozen=True, slots=True)
class ComponentRow:
    package_reference: str
    reference: str
    name: str
    strategy: str
    budget_reference: str | None
    quantity: Decimal | None
    unit: str | None
    amount: Decimal | None
    currency: str | None


@dataclass(frozen=True, slots=True)
class StatusRow:
    package_reference: str
    status: str
    date: date


@dataclass(frozen=True, slots=True)
class AlertRow:
    package_reference: str
    kind: str
    status: str
    reason: str
    linked_milestone: str | None


@dataclass(frozen=True, slots=True, kw_only=True)
class PurchasePlanExport:
    title: str
    as_of: date
    packages: tuple[PackageRow, ...] = ()
    deadlines: tuple[DeadlineRow, ...] = ()
    components: tuple[ComponentRow, ...] = ()
    history: tuple[StatusRow, ...] = ()
    alerts: tuple[AlertRow, ...] = ()
    indicator: str | None = None


_CellValue = str | int | Decimal | date | None
_Row = PackageRow | DeadlineRow | ComponentRow | StatusRow | AlertRow
_Column = tuple[str, int]
_NAVY = "18304A"
_TEAL = "006C66"
_TEXT = "142834"
_MUTED = "415969"
_STRIPE = PatternFill("solid", fgColor="EEF5F7")
_WHITE = "FFFFFF"
_HEADER = 6
_MAX_CELL_CHARS = 32_767  # Excel cell limit; never rely on implicit openpyxl truncation.
_MAX_SHEET_ROWS = 1_048_576


def _write_value(cell: Cell, value: _CellValue) -> None:
    if isinstance(value, str):
        if len(value) > _MAX_CELL_CHARS:
            raise ValueError("El texto supera el límite de una celda de Excel")
        cell.value = value
        # openpyxl otherwise interprets a leading '=' or a reserved Excel error literal.
        # Explicit OOXML text preserves the literal value without modifying it with an apostrophe.
        cell.data_type = "s"
    else:
        cell.value = value
        if isinstance(value, date):
            cell.number_format = "dd/mm/yyyy"
        elif isinstance(value, Decimal):
            cell.number_format = "#,##0.00####"


def _sheet_header(sheet: Worksheet, data: PurchasePlanExport, columns: Sequence[_Column]) -> None:
    last = get_column_letter(len(columns))
    sheet.sheet_view.showGridLines = False
    sheet.freeze_panes = "B7"
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A4
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.print_title_rows = "1:6"
    for row in (1, 2, 5):
        sheet.merge_cells(f"A{row}:{last}{row}")
    _write_value(sheet["A1"], f"Plan de compras · {data.title}")
    sheet["A1"].font = Font(size=18, bold=True, color=_WHITE)
    sheet["A1"].fill = PatternFill("solid", fgColor=_NAVY)
    sheet["A1"].alignment = Alignment(indent=1, vertical="center", wrap_text=True)
    sheet.row_dimensions[1].height = 38
    sheet["A2"] = sheet.title
    sheet["A2"].font = Font(size=12, bold=True, color=_TEAL)
    sheet.row_dimensions[2].height = 22
    sheet["A4"] = "Fecha de corte"
    _write_value(sheet["B4"], data.as_of)
    for location in ("A4", "B4"):
        sheet[location].font = Font(bold=True, color=_MUTED)
    _write_value(sheet["A5"], data.indicator or "Compras en plazo: sin evaluación para esta fecha.")
    sheet["A5"].alignment = Alignment(vertical="center", wrap_text=True)
    sheet["A5"].font = Font(italic=True, color=_MUTED)
    sheet.row_dimensions[5].height = 30
    for idx, (heading, width) in enumerate(columns, start=1):
        sheet.column_dimensions[get_column_letter(idx)].width = width
        cell = sheet.cell(_HEADER, idx, heading)
        cell.font = Font(bold=True, color=_WHITE)
        cell.fill = PatternFill("solid", fgColor=_TEAL)
        cell.alignment = Alignment(wrap_text=True, vertical="center", indent=1)
    sheet.row_dimensions[_HEADER].height = 31


def _line_count(text: str, width: int) -> int:
    return sum(max(1, ceil(len(line) / (width - 3))) for line in text.split("\n"))


def _add_sheet(
    book: Workbook,
    *,
    name: str,
    data: PurchasePlanExport,
    columns: Sequence[_Column],
    rows: Sequence[_Row],
) -> None:
    if len(rows) > _MAX_SHEET_ROWS - _HEADER:
        raise ValueError("El plan supera el límite de filas de Excel")
    sheet = book.create_sheet(name)
    _sheet_header(sheet, data, columns)
    for index, row in enumerate(rows, start=_HEADER + 1):
        num_lines = 1
        for idx, (value, (_, width)) in enumerate(zip(astuple(row), columns, strict=True), start=1):
            cell = sheet.cell(index, idx)
            _write_value(cell, value)
            cell.font = Font(color=_TEXT, bold=idx == 1)
            cell.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True, indent=1)
            if index % 2:
                cell.fill = _STRIPE
            if isinstance(value, str):
                num_lines = max(num_lines, _line_count(value, width))
        sheet.row_dimensions[index].height = min(409, max(22, num_lines * 15 + 6))
    sheet.auto_filter.ref = f"A{_HEADER}:{get_column_letter(len(columns))}{_HEADER + len(rows)}"


def build_purchase_plan_excel(data: PurchasePlanExport) -> bytes:
    """Return a Spanish workbook. Blank cells mean no supplied value, never zero."""
    book = Workbook()
    book.remove(book.active)
    _add_sheet(
        book,
        name="Paquetes",
        data=data,
        rows=data.packages,
        columns=(
            ("Paquete", 16),
            ("Nombre", 28),
            ("Código WBS", 15),
            ("Nodo de la WBS", 27),
            ("Línea base aprobada", 22),
            ("Estado actual", 24),
            ("Incoterm", 14),
            ("Actividad del cronograma", 27),
        ),
    )
    _add_sheet(
        book,
        name="Plazos",
        data=data,
        rows=data.deadlines,
        columns=(
            ("Paquete", 16),
            ("Concepto", 30),
            ("Tipo de dato", 22),
            ("Fecha o días", 19),
            ("Fuente del plan", 35),
            ("Referencia aprobada", 37),
        ),
    )
    _add_sheet(
        book,
        name="Componentes",
        data=data,
        rows=data.components,
        columns=(
            ("Paquete", 16),
            ("Componente", 15),
            ("Nombre", 22),
            ("Estrategia", 25),
            ("Partida de referencia", 30),
            ("Cantidad", 13),
            ("Unidad", 12),
            ("Importe", 15),
            ("Moneda", 11),
        ),
    )
    _add_sheet(
        book,
        name="Historial",
        data=data,
        rows=data.history,
        columns=(
            ("Paquete", 16),
            ("Estado registrado", 37),
            ("Fecha del cambio", 23),
        ),
    )
    _add_sheet(
        book,
        name="Alertas",
        data=data,
        rows=data.alerts,
        columns=(
            ("Paquete", 16),
            ("Aviso", 27),
            ("Estado", 20),
            ("Motivo", 52),
            ("Hito o actividad en riesgo", 32),
        ),
    )
    with BytesIO() as buffer:
        book.save(buffer)
        return buffer.getvalue()
