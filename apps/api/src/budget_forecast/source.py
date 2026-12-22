"""Extract auditable leaf amounts, with no inferred denominations or formula caches."""

import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from io import BytesIO
from typing import Any
from zipfile import BadZipFile, ZipFile

from openpyxl import load_workbook
from openpyxl.utils.cell import get_column_letter
from openpyxl.utils.exceptions import InvalidFileException

from src.budget_forecast.summary import BudgetSourceExclusion, SourceLine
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
_WBS_CODES = {"wbs code"}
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
        "wbs_code": [],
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
            ("wbs_code", _WBS_CODES),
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
    # The exact BoQ header supplies the leaf identifier only when no existing
    # item-code column is present. Do not fill blank item codes row by row.
    codes = columns["code"] or columns["generic"] or columns["wbs_code"]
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


_EXCLUSION_TEXT = {
    "hidden_sheet": "La hoja está oculta. Hazla visible si contiene partidas que deben compararse.",
    "unrecognized_sheet": "No se encontró una tabla con código de partida e importe. Revisa los encabezados.",
    "empty_sheet": "La hoja no contiene partidas.",
    "unmapped_budget_row": "Hay un posible importe fuera de la tabla. Mueve la partida debajo de sus encabezados si corresponde al presupuesto.",
    "ambiguous_budget_headers": "Hay varias columnas posibles para un mismo dato. Deja un único encabezado por dato.",
    "missing_currency_header": "Indica la moneda en una columna o en el encabezado del importe.",
    "unverified_xlsx_cell": "La celda contiene una fórmula o un error. Guarda un valor literal y revisa el importe.",
    "xlsx_currency_conflicts_with_header": "La moneda de la partida no coincide con la del encabezado.",
    "xlsx_currency_conflicts_with_amount": "La moneda indicada no coincide con la del importe o su formato.",
    "missing_or_invalid_currency": "Indica una moneda con su código de tres letras (por ejemplo, EUR).",
    "missing_or_invalid_item_code": "Falta un código de partida válido. Corrígelo para emparejar la partida.",
    "invalid_item_description": "La descripción no es texto válido o es demasiado larga.",
    "invalid_or_excessively_precise_amount": "Falta un importe válido, es ambiguo o tiene demasiados decimales.",
    "duplicate_item_code": "El código está repetido. Usa un código único por partida en todo el archivo.",
}


@dataclass(frozen=True, slots=True)
class BudgetWorkbook:
    lines: list[SourceLine]
    exclusions: list[BudgetSourceExclusion]


def _sheet_exclusion(sheet: str, reason: str, locator: str | None = None) -> BudgetSourceExclusion:
    return BudgetSourceExclusion(
        scope="sheet",
        sheet=sheet,
        locator=locator or sheet,
        item_code=None,
        reason=reason,
        reason_text=_EXCLUSION_TEXT[reason],
    )


def _row_exclusion(
    sheet: str, locator: str, reason: str, code: str | None
) -> BudgetSourceExclusion:
    return BudgetSourceExclusion(
        scope="row",
        sheet=sheet,
        locator=locator,
        item_code=code,
        reason=reason,
        reason_text=_EXCLUSION_TEXT[reason],
    )


def _row_line(
    cells: Sequence[Any],
    sheet: str,
    row: int,
    header: tuple[dict[str, int], tuple[int, ...], str | None],
) -> SourceLine | None:
    indices, measures, denomination = header
    code = _value(cells, indices["code"], sheet, row)
    description = _value(cells, indices.get("description"), sheet, row)
    # Explicit roll-ups are not partidas. A formula on an explicit subtotal
    # is not used. Never treat an unrecognized numeric row as a roll-up.
    if _label(code) in _TOTALS or (_empty(code) and _label(description) in _TOTALS):
        return None
    if (
        isinstance(code, str)
        and code.endswith("#")
        and measures
        and all(_empty(_value(cells, i, sheet, row)) for i in measures)
    ):
        return None
    amount_col = indices["amount"]
    cell_name = f"{get_column_letter(amount_col + 1)}{row}"
    locator = f"{sheet}!{cell_name}"
    raw_currency = _value(cells, indices.get("currency"), sheet, row)
    currency = _currency(raw_currency if not _empty(raw_currency) else denomination, locator)
    if denomination and currency != denomination:
        raise BudgetSourceError("xlsx_currency_conflicts_with_header", locator)
    raw_amount = _value(cells, amount_col, sheet, row)
    try:
        number_format = (
            getattr(cells[amount_col], "number_format", "") if amount_col < len(cells) else ""
        )
        ExcelFileParser._require_budget_currency_consistency(
            raw_amount, currency, locator=locator, number_format=number_format or ""
        )
    except ExcelParsingError as exc:
        raise BudgetSourceError("xlsx_currency_conflicts_with_amount", locator) from exc
    return SourceLine(
        _code(code, locator),
        _description(description, locator),
        _amount(raw_amount, locator, xlsx=True),
        currency,
        sheet,
        cell_name,
        locator,
    )


def _row_code(cells: Sequence[Any], index: int, locator: str) -> str | None:
    if index >= len(cells) or cells[index].data_type in ("f", "e"):
        return None
    try:
        return _code(cells[index].value, locator)
    except BudgetSourceError:
        return None


def _looks_like_amount(cell: Any) -> bool:
    if cell.data_type in ("f", "e"):
        return True
    if isinstance(cell.value, (int, float)) and not isinstance(cell.value, bool):
        return True
    if not isinstance(cell.value, str) or not any(c.isdigit() for c in cell.value):
        return False
    try:
        return ExcelFileParser._coerce_budget_decimal(cell.value) is not None
    except ExcelParsingError:
        return False


def _inspect_sheet(sheet: Any) -> BudgetWorkbook:
    if sheet.sheet_state != "visible":
        return BudgetWorkbook([], [_sheet_exclusion(sheet.title, "hidden_sheet")])
    if (sheet.max_row or 0) > _MAX_SHEET_ROWS or (sheet.max_column or 0) > _MAX_COLUMNS:
        raise BudgetSourceError("budget_worksheet_too_large", sheet.title)
    sheet.reset_dimensions()
    header = None
    lines: list[SourceLine] = []
    exclusions: list[BudgetSourceExclusion] = []
    before_header: list[tuple[int, Sequence[Any]]] = []
    nonempty = False
    for row, cells in enumerate(sheet.iter_rows(), start=1):
        location = f"{sheet.title}!{row}"
        if row > _MAX_SHEET_ROWS or len(cells) > _MAX_COLUMNS:
            raise BudgetSourceError("budget_worksheet_too_large", location)
        if not any(not _empty(cell.value) for cell in cells):
            continue
        nonempty = True
        if header is None:
            try:
                header = _header(cells, location)
            except BudgetSourceError as exc:
                return BudgetWorkbook([], [_sheet_exclusion(sheet.title, exc.code, exc.locator)])
            if header is None:
                # Keep whole rows only when at least one cell looks like an amount.
                if any(_looks_like_amount(cell) for cell in cells):
                    before_header.append((row, cells))
                continue
            code_col, amount_col = header[0]["code"], header[0]["amount"]
            for earlier_row, earlier_cells in before_header:
                if amount_col >= len(earlier_cells) or not _looks_like_amount(
                    earlier_cells[amount_col]
                ):
                    continue
                earlier_code = _row_code(earlier_cells, code_col, location)
                if _label(earlier_code) in _TOTALS:
                    continue
                earlier_location = f"{sheet.title}!{get_column_letter(amount_col + 1)}{earlier_row}"
                exclusions.append(
                    _row_exclusion(
                        sheet.title, earlier_location, "unmapped_budget_row", earlier_code
                    )
                )
            before_header.clear()
            continue
        try:
            line = _row_line(cells, sheet.title, row, header)
            if line is not None:
                lines.append(line)
        except BudgetSourceError as exc:
            exclusions.append(
                _row_exclusion(
                    sheet.title,
                    exc.locator or location,
                    exc.code,
                    _row_code(cells, header[0]["code"], location),
                )
            )
        if len(lines) + len(exclusions) > MAX_LINES:
            raise BudgetSourceError("budget_line_count_out_of_range")
    if header is None or (not lines and not exclusions):
        return BudgetWorkbook(
            [],
            [
                _sheet_exclusion(
                    sheet.title,
                    "unrecognized_sheet" if nonempty and header is None else "empty_sheet",
                )
            ],
        )
    return BudgetWorkbook(lines, exclusions)


def _drop_duplicate_codes(workbook: BudgetWorkbook) -> BudgetWorkbook:
    counts: dict[str, int] = {}
    for line in workbook.lines:
        counts[line.item_code] = counts.get(line.item_code, 0) + 1
    # A code on an invalid row still makes a valid row with the same code
    # ambiguous; don't make it look as though one of the two was selected.
    for exclusion in workbook.exclusions:
        if exclusion.item_code is not None:
            counts[exclusion.item_code] = counts.get(exclusion.item_code, 0) + 1
    lines = []
    for line in workbook.lines:
        if counts[line.item_code] == 1:
            lines.append(line)
        else:
            workbook.exclusions.append(
                _row_exclusion(
                    line.sheet or "", line.locator, "duplicate_item_code", line.item_code
                )
            )
    return BudgetWorkbook(lines, workbook.exclusions)


def extract_xlsx_budget(source: bytes) -> BudgetWorkbook:
    """Return the verified subset AND every excluded worksheet or partida."""
    try:
        with ZipFile(BytesIO(source)) as archive:
            if sum(entry.file_size for entry in archive.infolist()) > _MAX_UNCOMPRESSED:
                raise BudgetSourceError("budget_workbook_too_large")
        book = load_workbook(BytesIO(source), read_only=True, data_only=False, keep_links=False)
        try:
            if len(book.sheetnames) > _MAX_WORKSHEETS:
                raise BudgetSourceError("budget_workbook_too_large")
            workbook = BudgetWorkbook([], [])
            worksheets = {sheet.title: sheet for sheet in book.worksheets}
            for name in book.sheetnames:
                if name not in worksheets:
                    workbook.exclusions.append(_sheet_exclusion(name, "unrecognized_sheet"))
                    continue
                result = _inspect_sheet(worksheets[name])
                workbook.lines.extend(result.lines)
                workbook.exclusions.extend(result.exclusions)
                if len(workbook.lines) + len(workbook.exclusions) > MAX_LINES:
                    raise BudgetSourceError("budget_line_count_out_of_range")
            return _drop_duplicate_codes(workbook)
        finally:
            book.close()
    except BudgetSourceError:
        raise
    except (BadZipFile, InvalidFileException, KeyError, ValueError, OSError) as exc:
        raise BudgetSourceError("invalid_xlsx_workbook") from exc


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
