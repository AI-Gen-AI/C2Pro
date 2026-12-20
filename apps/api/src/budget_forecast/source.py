"""Extract auditable leaf amounts, with no inferred denominations or formula caches."""

import re
import unicodedata
from collections.abc import Mapping, Sequence
from decimal import Decimal, InvalidOperation
from io import BytesIO
from typing import Any
from zipfile import BadZipFile, ZipFile

from openpyxl import load_workbook
from openpyxl.utils.cell import get_column_letter
from openpyxl.utils.exceptions import InvalidFileException

from src.budget_forecast.summary import SourceLine
from src.documents.adapters.parsers.excel_file_parser import ExcelFileParser, ExcelParsingError

MAX_LINES = 10_000
_MAX_WORKSHEETS = 40
_MAX_SHEET_ROWS = 12_000
_MAX_COLUMNS = 96
_MAX_UNCOMPRESSED = 96 * 1024 * 1024
_CURRENCY = re.compile(r"[A-Z]{3}", flags=re.ASCII)
_CURRENCY_HEADER = re.compile(r"\s*\(([A-Za-z]{3})\)\s*$")


class BudgetSourceError(ValueError):
    """Stable, non-secret source validation error."""

    def __init__(self, code: str, locator: str | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.locator = locator


def _label(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    text = unicodedata.normalize("NFKD", value).lower()
    return " ".join(
        re.sub(r"[^a-z0-9]+", " ", "".join(c for c in text if not unicodedata.combining(c))).split()
    )


_CODES = {"codigo", "codigo partida", "codigo de partida", "item code", "code", "id partida"}
_GENERIC_CODES = {"item", "partida"}
_AMOUNTS = {
    "amount",
    "total",
    "importe",
    "importe total",
    "importe contratado",
    "importe previsto",
    "valor previsto",
    "forecast amount",
    "contracted amount",
    "coste previsto",
    "precio total",
}
_CURRENCIES = {"currency", "moneda", "divisa"}
_DESCRIPTIONS = {"descripcion", "description", "concepto", "resumen", "denominacion"}
_MEASURES = {
    "quantity",
    "cantidad",
    "medicion",
    "unit price",
    "precio unitario",
    "p unitario",
    "pu",
}
_TOTALS = {"total", "total general", "grand total", "total presupuesto", "total budget", "subtotal"}


def _empty(value: Any) -> bool:
    return value is None or isinstance(value, str) and not value.strip()


def _code(value: Any, locator: str) -> str:
    # Keep text codes including leading zeroes. Only an integral Excel numeric
    # can be a code; a decimal/floating identifier can lose significant digits.
    if isinstance(value, int) and not isinstance(value, bool) and 0 <= value < 10**15:
        value = str(value)
    if not isinstance(value, str):
        raise BudgetSourceError("missing_or_invalid_item_code", locator)
    result = unicodedata.normalize("NFC", value.strip())
    if not 1 <= len(result) <= 160 or any(unicodedata.category(c).startswith("C") for c in result):
        raise BudgetSourceError("missing_or_invalid_item_code", locator)
    return result


def _currency(value: Any, locator: str) -> str:
    result = value.strip().upper() if isinstance(value, str) else ""
    if not _CURRENCY.fullmatch(result):
        raise BudgetSourceError("missing_or_invalid_currency", locator)
    return result


def _amount(value: Any, locator: str, *, xlsx: bool = False) -> Decimal:
    try:
        if isinstance(value, bool) or not isinstance(value, (int, float, str, Decimal)):
            raise InvalidOperation
        if xlsx:
            result = ExcelFileParser._coerce_budget_decimal(value)
        else:
            # Parsed BC3 amounts are already normalized numbers, not locale-formatted cells.
            if isinstance(value, str) and re.fullmatch(r"-?\d+(?:\.\d+)?", value.strip()) is None:
                raise InvalidOperation
            result = Decimal(str(value))
        if result is None or not result.is_finite() or abs(result) >= Decimal("1e18"):
            raise InvalidOperation
        if result != result.quantize(Decimal("0.000001")):
            raise InvalidOperation
    except (InvalidOperation, ExcelParsingError) as exc:
        raise BudgetSourceError("invalid_or_excessively_precise_amount", locator) from exc
    return result


def _description(value: Any, locator: str) -> str | None:
    if _empty(value):
        return None
    if not isinstance(value, str) or len(value.strip()) > 2000:
        raise BudgetSourceError("invalid_item_description", locator)
    return value.strip()


def _verified_lines(lines: list[SourceLine]) -> list[SourceLine]:
    if not 1 <= len(lines) <= MAX_LINES:
        raise BudgetSourceError("budget_line_count_out_of_range")
    seen: set[str] = set()
    for line in lines:
        if line.item_code in seen:
            raise BudgetSourceError("duplicate_item_code", line.locator)
        seen.add(line.item_code)
    return lines


def _header(
    cells: Sequence[Any], locator: str
) -> tuple[dict[str, int], tuple[int, ...], str | None] | None:
    columns: dict[str, list[int]] = {
        "code": [],
        "generic": [],
        "amount": [],
        "currency": [],
        "description": [],
    }
    measures: list[int] = []
    denomination = None
    for i, cell in enumerate(cells):
        value = cell.value
        if not isinstance(value, str) or cell.data_type == "f":
            continue
        suffix = _CURRENCY_HEADER.search(value)
        label = _label(value[: suffix.start()] if suffix else value)
        for field, labels in (
            ("code", _CODES),
            ("generic", _GENERIC_CODES),
            ("amount", _AMOUNTS),
            ("currency", _CURRENCIES),
            ("description", _DESCRIPTIONS),
        ):
            if label in labels:
                columns[field].append(i)
                if field == "amount" and suffix:
                    denomination = _currency(suffix[1], locator)
                break
        if label in _MEASURES:
            measures.append(i)
    codes = columns["code"] or columns["generic"]
    if not codes or not columns["amount"]:
        return None
    if len(codes) != 1 or any(
        len(columns[name]) > 1 for name in ("amount", "currency", "description")
    ):
        raise BudgetSourceError("ambiguous_budget_headers", locator)
    if not columns["currency"] and denomination is None:
        raise BudgetSourceError("missing_currency_header", locator)
    indices = {"code": codes[0], "amount": columns["amount"][0]}
    for name in ("currency", "description"):
        if columns[name]:
            indices[name] = columns[name][0]
    if columns["code"] and not columns["description"] and len(columns["generic"]) == 1:
        indices["description"] = columns["generic"][0]
    return indices, tuple(measures), denomination


def _value(cells: Sequence[Any], index: int | None, sheet: str, row_number: int) -> Any:
    if index is None or index >= len(cells):
        return None
    cell = cells[index]
    if cell.data_type in ("f", "e"):
        raise BudgetSourceError(
            "unverified_xlsx_cell", f"{sheet}!{get_column_letter(index + 1)}{row_number}"
        )
    return cell.value


def parse_xlsx_budget(source: bytes) -> list[SourceLine]:
    """Read each worksheet with a literal line table, excluding explicit subtotals."""
    try:
        # Upload length does not bound ZIP expansion or worksheet dimensions.
        with ZipFile(BytesIO(source)) as archive:
            if sum(entry.file_size for entry in archive.infolist()) > _MAX_UNCOMPRESSED:
                raise BudgetSourceError("budget_workbook_too_large")
        book = load_workbook(BytesIO(source), read_only=True, data_only=False, keep_links=False)
    except (BadZipFile, InvalidFileException, KeyError, ValueError, OSError) as exc:
        if isinstance(exc, BudgetSourceError):
            raise
        raise BudgetSourceError("invalid_xlsx_workbook") from exc
    try:
        if len(book.worksheets) > _MAX_WORKSHEETS:
            raise BudgetSourceError("budget_workbook_too_large")
        result: list[SourceLine] = []
        for sheet in book.worksheets:
            if sheet.sheet_state != "visible":
                continue  # Hidden templates and prior scenarios are not part of the selected budget.
            if (sheet.max_row or 0) > _MAX_SHEET_ROWS or (sheet.max_column or 0) > _MAX_COLUMNS:
                raise BudgetSourceError("budget_worksheet_too_large", sheet.title)
            # Ignore possibly undersized dimension metadata in a manually produced XLSX.
            # Parse with actual row and column bounds; never silently truncate at the cap.
            sheet.reset_dimensions()
            header = None
            for row_number, cells in enumerate(sheet.iter_rows(), start=1):
                location = f"{sheet.title}!{row_number}"
                if row_number > _MAX_SHEET_ROWS or len(cells) > _MAX_COLUMNS:
                    raise BudgetSourceError("budget_worksheet_too_large", location)
                if header is None:
                    header = _header(cells, location)
                    continue
                if not any(not _empty(cell.value) for cell in cells):
                    continue
                indices, measures, denomination = header

                code = _value(cells, indices["code"], sheet.title, row_number)
                description = _value(cells, indices.get("description"), sheet.title, row_number)
                # Explicit roll-up labels are not item codes; hierarchical exports
                # also mark chapter totals by blank measurements/price and a code ending '#'.
                if _label(code) in _TOTALS or (_empty(code) and _label(description) in _TOTALS):
                    continue
                if (
                    isinstance(code, str)
                    and code.endswith("#")
                    and measures
                    and all(_empty(_value(cells, i, sheet.title, row_number)) for i in measures)
                ):
                    continue
                amount_col = indices["amount"]
                cell_name = f"{get_column_letter(amount_col + 1)}{row_number}"
                locator = f"{sheet.title}!{cell_name}"
                raw_currency = _value(cells, indices.get("currency"), sheet.title, row_number)
                currency = _currency(
                    raw_currency if not _empty(raw_currency) else denomination, locator
                )
                if denomination and currency != denomination:
                    raise BudgetSourceError("xlsx_currency_conflicts_with_header", locator)
                raw_amount = _value(cells, amount_col, sheet.title, row_number)
                try:
                    number_format = (
                        getattr(cells[amount_col], "number_format", "")
                        if amount_col < len(cells)
                        else ""
                    )
                    ExcelFileParser._require_budget_currency_consistency(
                        raw_amount, currency, locator=locator, number_format=number_format or ""
                    )
                except ExcelParsingError as exc:
                    raise BudgetSourceError("xlsx_currency_conflicts_with_amount", locator) from exc
                result.append(
                    SourceLine(
                        _code(code, locator),
                        _description(description, locator),
                        _amount(raw_amount, locator, xlsx=True),
                        currency,
                        sheet.title,
                        cell_name,
                        locator,
                    )
                )
                if len(result) > MAX_LINES:
                    raise BudgetSourceError("budget_line_count_out_of_range")
        return _verified_lines(result)
    except (BadZipFile, InvalidFileException, KeyError, ValueError, OSError) as exc:
        if isinstance(exc, BudgetSourceError):
            raise
        raise BudgetSourceError("invalid_xlsx_workbook") from exc
    finally:
        book.close()


def parse_bc3_budget(parsed: Mapping[str, Any]) -> list[SourceLine]:
    """Read leaf partidas from the established parsed BC3 budget representation.

    A missing denomination, code or extended amount is an error, not licence to
    use a default currency, a chapter subtotal or the price of a single unit.
    """
    header = parsed.get("header")
    root_currency = parsed.get("currency")
    header_currency = header.get("currency") if isinstance(header, Mapping) else None
    if (
        not _empty(root_currency)
        and not _empty(header_currency)
        and _currency(root_currency, "BC3:header") != _currency(header_currency, "BC3:header")
    ):
        raise BudgetSourceError("conflicting_bc3_currency", "BC3:header")
    default_currency = header_currency if _empty(root_currency) else root_currency
    chapters = parsed.get("chapters")
    if not isinstance(chapters, list):
        raise BudgetSourceError("unsupported_parsed_bc3_budget")
    result: list[SourceLine] = []
    for chapter in chapters:
        if not isinstance(chapter, Mapping) or not isinstance(chapter.get("units"), list):
            raise BudgetSourceError("unsupported_parsed_bc3_budget")
        if chapter.get("chapters"):
            # A different parser shape must be integrated explicitly; omitting
            # an unvisited subchapter would understate the budget.
            raise BudgetSourceError("unsupported_parsed_bc3_budget")
        for unit in chapter["units"]:
            if not isinstance(unit, Mapping) or unit.get("units") or unit.get("chapters"):
                raise BudgetSourceError("unsupported_parsed_bc3_budget")
            code = _code(unit.get("code"), "BC3:partida")
            locator = f"BC3:partida:{code}"
            unit_currency = unit.get("currency")
            denomination = _currency(
                default_currency if _empty(unit_currency) else unit_currency, locator
            )
            if not _empty(default_currency) and denomination != _currency(
                default_currency, "BC3:header"
            ):
                raise BudgetSourceError("conflicting_bc3_currency", locator)
            result.append(
                SourceLine(
                    code,
                    _description(unit.get("description"), locator),
                    _amount(unit.get("total"), locator),
                    denomination,
                    None,
                    None,
                    locator,
                )
            )
            if len(result) > MAX_LINES:
                raise BudgetSourceError("budget_line_count_out_of_range")
    return _verified_lines(result)
