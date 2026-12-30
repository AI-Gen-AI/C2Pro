"""
Excel Parser Adapter. TS-UD-DOC-XLS-001.

This adapter provides functionality to parse schedule and budget data from Excel files
using the openpyxl library, encapsulating external library details.
"""

import asyncio
import math
import re
import unicodedata
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from io import BytesIO
from numbers import Number
from pathlib import Path
from typing import Any, cast

import openpyxl
from openpyxl.styles.numbers import is_date_format
from openpyxl.utils.cell import range_boundaries
from openpyxl.utils.datetime import from_excel, to_excel
from openpyxl.utils.exceptions import InvalidFileException


class ExcelParsingError(Exception):
    """Custom exception for Excel parsing errors."""

    pass


class ForecastBudgetUpload(ExcelParsingError):
    """An explicitly labelled amount-only forecast needs its strict upload parser."""


FORECAST_AMOUNT_HEADERS = frozenset({"importe previsto", "valor previsto", "forecast amount", "coste previsto"})


class SourceRows(list[dict[str, Any]]):
    """Rows with workbook-level coverage, without altering the clean row schema."""

    def __init__(self, rows: list[dict[str, Any]] | None = None) -> None:
        super().__init__(rows or [])
        self.coverage: dict[str, Any] = {}


class BudgetRows(SourceRows):
    """TS-COH-BUD-RECON-004: budget line items with optional declared total."""

    def __init__(
        self,
        rows: list[dict[str, Any]] | None = None,
        *,
        stated_total: float | None = None,
    ) -> None:
        super().__init__(rows or [])
        self.stated_total = stated_total
        # S4: WHERE the declared total sits in the source (``Sheet!row``), so a finding that rests on it can point at
        # the exact original row. ``declared_total_rows`` keeps every such row (the declared-total row is not a line
        # item and is not among the rows), each with its label and cell values as parsed.
        self.stated_total_locator: str | None = None
        self.declared_total_rows: list[dict[str, Any]] = []
        # Denominations stated in the Currency column (lines and declared total),
        # so a stated total is never compared across currencies without one.
        self.currencies: set[str] = set()



class _FormulaEvaluator:
    """Evaluate bounded deterministic Excel expressions from the original workbook only."""

    _functions = frozenset({"SUM", "SUMPRODUCT", "ROUND", "ROUNDUP", "ROUNDDOWN", "MIN",
                            "MAX", "AVERAGE", "ABS", "IF", "IFERROR", "DATE", "DAY", "MONTH",
                            "YEAR", "DAYS", "WORKDAY", "NETWORKDAYS", "EDATE", "EOMONTH"})

    def __init__(self, workbook: Any) -> None:
        self.workbook = workbook
        self.sheets = {sheet.title.upper(): sheet for sheet in workbook.worksheets}
        self.cache: dict[tuple[str, str], Any] = {}
        self.active: set[tuple[str, str]] = set()
        self.recalculated: set[str] = set()
        self.references = 0

    def cell(self, sheet: Any, cell: Any) -> Any:
        value = cell.value
        if cell.data_type == "e":
            raise ExcelParsingError("Unverified formula dependency: Excel error cell")
        if cell.data_type != "f":
            return to_excel(value, self.workbook.epoch) if isinstance(value, (date, datetime)) else value
        key = (sheet.title, cell.coordinate)
        if key in self.cache:
            return self.cache[key]
        if key in self.active or len(self.active) >= 64 or len(self.cache) >= 10000:
            raise ExcelParsingError("Unverified formula: circular dependency or evaluation limit")
        # Never load external workbooks, evaluate volatile functions, or use formula caches.
        if not isinstance(value, str) or len(value) > 2048 or any(c in value for c in "[]{}\\"):
            raise ExcelParsingError("Unverified formula: unsupported expression")
        names = {name.upper() for name in re.findall(r"([A-Za-z_][A-Za-z_0-9.]*)\s*\(", value)}
        if self.workbook.epoch.year == 1904 and names & {"DATE", "DAY", "MONTH", "YEAR", "DAYS", "WORKDAY", "NETWORKDAYS", "EDATE", "EOMONTH"}:
            raise ExcelParsingError("Unverified formula: calendar function with 1904 date system")
        if not names <= self._functions:
            raise ExcelParsingError("Unverified formula: unsupported or volatile function")
        self.active.add(key)
        try:
            import formulas
            import numpy as np

            compiled = formulas.Parser().ast(value)[1].compile()
            args = []
            for reference in compiled.inputs:
                target = sheet
                if "!" in reference:
                    name, reference = reference.rsplit("!", 1)
                    target = self.sheets[name.strip("'").replace("''", "'").upper()]
                if not re.fullmatch(r"\$?[A-Z]{1,3}\$?[1-9][0-9]*(?::\$?[A-Z]{1,3}\$?[1-9][0-9]*)?", reference):
                    raise ExcelParsingError("Unverified formula: unsupported reference")
                c1, r1, c2, r2 = range_boundaries(reference)
                if not all((c1, r1, c2, r2)) or c2 > 16384 or r2 > 1048576:
                    raise ExcelParsingError("Unverified formula: invalid reference")
                self.references += (c2 - c1 + 1) * (r2 - r1 + 1)
                if self.references > 100000:
                    raise ExcelParsingError("Unverified formula: workbook reference limit")
                if r2 > target.max_row or c2 > target.max_column:
                    raise ExcelParsingError("Unverified formula: reference outside populated worksheet")
                block = [[self.cell(target, target.cell(r, c)) for c in range(c1, c2 + 1)]
                         for r in range(r1, r2 + 1)]
                # A blank is supported only in ranges, where Excel SUM ignores it.
                if ":" not in reference and block[0][0] is None:
                    raise ExcelParsingError("Unverified formula: empty scalar dependency")
                if any(v is None for line in block for v in line) and not names <= {"SUM"}:
                    raise ExcelParsingError("Unverified formula: empty range dependency")
                args.append(np.array(block, dtype=object) if ":" in reference else block[0][0])
            result = compiled(*args)
            if hasattr(result, "item"):
                result = result.item()
            if isinstance(result, bool) or not isinstance(result, (int, float)) or not math.isfinite(result):
                raise ExcelParsingError("Unverified formula: non-numeric or Excel error result")
            self.cache[key] = result
            self.recalculated.add(f"{sheet.title}!{cell.coordinate}")
            return result
        except ExcelParsingError:
            raise
        except Exception as exc:
            raise ExcelParsingError("Unverified formula: evaluation failed") from exc
        finally:
            self.active.remove(key)

    def value(self, sheet: Any, cell: Any, *, date_field: bool) -> Any:
        result = self.cell(sheet, cell)
        if date_field and is_date_format(cell.number_format):
            converted = from_excel(result, self.workbook.epoch)
            if not isinstance(converted, (datetime, date)):
                raise ExcelParsingError("Unverified formula: invalid calendar date")
            return converted
        return result

# ---------------------------------------------------------------------------
# Budget category inference (best-effort). Parallels the multi-factor detection
# in coherence/rules_engine/deterministic.py, kept local to avoid a documents ->
# coherence import. Time-priced rows are labor/rental (service); equipment nouns
# are equipment; measured goods are material.
# ---------------------------------------------------------------------------
_TIME_UNIT_TOKENS = frozenset({
    "mes", "meses", "month", "months", "mo", "h", "hr", "hora", "horas",
    "hour", "hours", "hh", "jornada", "jornadas", "dia", "dias", "day", "days",
    "semana", "semanas", "week", "weeks", "ano", "anio", "anios", "year", "years",
})
_LABOR_NAME_TOKENS = (
    "soldador", "montador", "electricista", "ayudante", "peon", "peones",
    "oficial", "operario", "operador", "encargado", "capataz", "ingeniero",
    "tecnico", "jefe", "director", "administrativo", "auxiliar", "jornalero",
    "maquinista", "conductor", "gruista", "mano de obra",
)
_EQUIPMENT_NAME_TOKENS = (
    "bomba", "motor", "variador", "cuadro", "valvula", "grupo", "compresor",
    "generador", "transformador", "ventilador", "equipo", "maquina",
    "arrancador", "caldera", "carretilla",
)
_MATERIAL_UNIT_TOKENS = frozenset({
    "ud", "u", "uds", "unidad", "m", "m2", "m3", "ml", "mm", "cm", "km",
    "kg", "g", "gr", "t", "tn", "l", "lt",
})


# Short schedule aliases that must match a header EXACTLY (see ``_match_canonical``).
_EXACT_ONLY_ALIASES = frozenset({"start", "finish", "end"})


class ExcelFileParser:
    """
    Adapter class for parsing Excel files.
    Encapsulates the logic specific to the Excel format and `openpyxl` library.
    """

    @staticmethod
    def _select_sheet(workbook: Any, finder: Any, fields: set[str]) -> tuple[Any, int | None, list[str]]:
        # Evaluate every sheet, preferring richer matching headers; ties retain the active sheet.
        sheets = list(workbook.worksheets) or [workbook.active]
        matches = [(sheet, *finder(sheet)) for sheet in sheets]
        candidates = [m for m in matches if m[1] is not None]
        return max(candidates, key=lambda m: (len(set(m[2]) & fields), m[0] == workbook.active)) if candidates else (workbook.active, None, [])

    @staticmethod
    def _merged_anchors(sheet: Any, header: int, headers: list[str], fields: set[str]) -> dict[tuple[int, int], Any]:
        anchors: dict[tuple[int, int], Any] = {}
        for area in sheet.merged_cells.ranges:
            if area.min_row <= header or area.min_col != area.max_col or area.min_row == area.max_row:
                continue
            if area.min_col > len(headers) or headers[area.min_col - 1] not in fields:
                continue
            for row in range(area.min_row + 1, area.max_row + 1):
                anchors[row, area.min_col] = sheet.cell(area.min_row, area.min_col)
        return anchors

    @staticmethod
    def _coverage(workbook: Any, sheet: Any, evaluator: _FormulaEvaluator, warnings: list[str]) -> dict[str, Any]:
        other = [ws.title for ws in workbook.worksheets if ws.title != sheet.title]
        unverified = [f"{ws.title}!{c.coordinate}" for ws in workbook.worksheets for row in ws.iter_rows() for c in row
                      if c.data_type == "f" and f"{ws.title}!{c.coordinate}" not in evaluator.recalculated]
        return {"status": "PARTIAL" if other or unverified or warnings else "COMPLETE",
                "origin": "excel_file_parser", "processed_worksheets": [sheet.title],
                "unprocessed_worksheets": other, "unverified_formula_cells": unverified,
                "recalculated_formula_cells": sorted(evaluator.recalculated), "warnings": warnings}

    @staticmethod
    def _row_values(sheet: Any, formula_sheet: Any, evaluator: _FormulaEvaluator, headers: list[str],
                    row: Any, row_index: int, anchors: dict[tuple[int, int], Any],
                    numeric_fields: set[str], consumed: set[str], *, include_evidence: bool,
                    family: str) -> tuple[dict[str, Any], dict[str, Any], dict[str, str]]:
        data = dict(zip(headers, row, strict=False))
        calculated: dict[str, Any] = {}
        merged: dict[str, str] = {}
        for col, field in enumerate(headers, 1):
            if field not in consumed:
                continue
            cell = anchors.get((row_index, col)) or formula_sheet.cell(row_index, col)
            if (row_index, col) in anchors:
                data[field] = cell.value
                merged[field] = f"{sheet.title}!{cell.coordinate}"
            if cell.data_type != "f":
                continue
            # Recalculate numerical fields only; identity and header labels remain literal.
            try:
                if field not in numeric_fields:
                    raise ExcelParsingError("Unverified formula in non-numeric evidence field")
                value = evaluator.value(formula_sheet, cell, date_field=field in {"start date", "end date"})
                data[field] = value
                calculated[field] = {"status": "recalculated", "formula": cell.value,
                                     "source_cell": f"{sheet.title}!{cell.coordinate}", "engine": "formulas"}
            except ExcelParsingError as exc:
                data[field] = None  # never fall back to stale Excel cache
                if include_evidence:
                    category = "date" if field in {"start date", "end date"} else "source"
                    error = (f"Unverified schedule {category} formula" if family == "schedule"
                             else "Unverified formula-derived budget evidence")
                    raise ExcelParsingError(f"{error} at {sheet.title}!{row_index} ({field}): {exc}") from exc
        return data, calculated, merged

    async def inspect_coverage(self, file_path: Path) -> dict[str, Any]:
        """Describe known workbook content this parser did not verify or evaluate."""
        return await asyncio.to_thread(self._inspect_coverage_sync, file_path)

    @classmethod
    def _inspect_coverage_sync(cls, file_path: Path) -> dict[str, Any]:
        workbook: Any | None = None
        try:
            workbook = openpyxl.load_workbook(file_path, data_only=False, read_only=True)
            # This inventory-only fallback has no family context; pick recognized
            # headers, or report no processed sheet when none match.
            candidates = []
            for finder, fields in ((cls._find_budget_headers, set(cls._budget_header_aliases())),
                                   (cls._find_schedule_headers, set(cls._schedule_header_aliases()))):
                sheet, header, headers = cls._select_sheet(workbook, finder, fields)
                if header is not None:
                    candidates.append((len(set(headers) & fields), sheet == workbook.active, sheet.title))
            processed_sheet = max(candidates)[2] if candidates else None
            unprocessed_worksheets = [
                sheet.title for sheet in workbook.worksheets if sheet.title != processed_sheet
            ]
            unverified_formula_cells = [
                f"{sheet.title}!{cell.coordinate}"
                for sheet in workbook.worksheets
                for row in sheet.iter_rows()
                for cell in row
                if cell.data_type == "f"
            ]
            return {
                "status": "PARTIAL" if unprocessed_worksheets or unverified_formula_cells else "COMPLETE",
                "origin": "excel_file_parser",
                "processed_worksheets": [processed_sheet] if processed_sheet is not None else [],
                "unprocessed_worksheets": unprocessed_worksheets,
                "unverified_formula_cells": unverified_formula_cells,
            }
        except (InvalidFileException, FileNotFoundError) as exc:
            raise ExcelParsingError(f"Failed to inspect Excel coverage: {exc}") from exc
        except Exception as exc:
            raise ExcelParsingError(f"Failed to inspect Excel coverage: {exc}") from exc
        finally:
            if workbook is not None and hasattr(workbook, "close"):
                workbook.close()

    async def parse_schedule(
        self, file_path: Path, *, include_evidence: bool = False,
        source_bytes: bytes | None = None
    ) -> list[dict[str, Any]]:
        """Run the synchronous XLSX lifecycle off the asyncio event loop."""
        return await asyncio.to_thread(
            self._parse_schedule_sync, file_path, include_evidence=include_evidence,
            source_bytes=source_bytes,
        )

    def _parse_schedule_sync(
        self, file_path: Path, *, include_evidence: bool = False,
        source_bytes: bytes | None = None
    ) -> list[dict[str, Any]]:
        """
        Parses schedule data from a standard Excel file format.

        Selects a worksheet by recognized schedule headers.
        Expected columns (case-insensitive): 'Task', 'Start Date', 'End Date', 'Duration'.

        Args:
            file_path: The path to the Excel file (.xlsx).
            include_evidence: Opt in to source-row identity and explicit ID columns.
                Clean literal row output stays compatible with legacy callers.
                The caller must separately verify the immutable revision SHA-256.

        Returns:
            A list of dictionaries, where each dictionary represents a schedule task.

        Raises:
            ExcelParsingError: If the file cannot be opened or does not match the expected format.
        """
        try:
            if source_bytes is not None and not include_evidence:
                raise ExcelParsingError("Source byte snapshot requires evidence mode")
            workbook = openpyxl.load_workbook(
                BytesIO(source_bytes) if source_bytes is not None else file_path,
                data_only=True,
                keep_links=False,
            )
            sheet, header_row_index, headers = self._select_sheet(
                workbook, lambda ws: self._find_schedule_headers(ws, include_evidence=include_evidence),
                set(self._schedule_header_aliases(include_evidence=include_evidence)),
            )
            formula_workbook = (
                openpyxl.load_workbook(
                    BytesIO(source_bytes) if source_bytes is not None else file_path,
                    data_only=False,
                    keep_links=False,
                )
            )
            formula_sheet = (formula_workbook[sheet.title] if isinstance(sheet.title, str) else formula_workbook.active) if formula_workbook is not None else None
            if formula_sheet is None:
                raise ExcelParsingError(
                    "Formula workbook unavailable for verified schedule evidence"
                )
            # Both parsing modes use the original formula-bearing worksheet.
            evidence_formula_sheet = (
                formula_sheet if formula_sheet is not None else sheet
            )

            if header_row_index is None:
                expected_headers = ["task/actividad", "start date/inicio", "end date/fin"]
                raise ExcelParsingError(
                    f"Missing one or more required headers: {', '.join(expected_headers)}"
                )

            # Formula-derived cached header labels never authorize source columns.
            for column_index in range(1, len(headers) + 1):
                if evidence_formula_sheet.cell(row=header_row_index, column=column_index).data_type == "f":
                    raise ExcelParsingError(
                        "Unverified formula-derived schedule header at "
                        f"{sheet.title}!{header_row_index} column {column_index}"
                    )

            if include_evidence:
                consumed = {
                    "task", "start date", "end date", "duration", "wbs",
                    "predecessors", "activity id", "milestone id", "wbs node id",
                }
                duplicates = {h for h in headers if h in consumed and headers.count(h) > 1}
                if duplicates:
                    raise ExcelParsingError("Duplicate canonical schedule evidence columns: " + ", ".join(sorted(duplicates)))
            evaluator = _FormulaEvaluator(formula_workbook or workbook)
            fields = {"task", "start date", "end date", "duration", "wbs", "predecessors", "activity id", "milestone id", "wbs node id"}
            anchors = self._merged_anchors(evidence_formula_sheet, header_row_index, headers, {"task", "wbs", "start date", "end date"})
            schedule_data = SourceRows()
            for row_index, row in enumerate(
                sheet.iter_rows(min_row=header_row_index + 1, values_only=True),
                start=header_row_index + 1,
            ):
                row_data, calculated, merged = self._row_values(
                    sheet, evidence_formula_sheet, evaluator, headers, row, row_index, anchors,
                    {"start date", "end date", "duration"}, fields, include_evidence=include_evidence, family="schedule",
                )
                if not any(row_data.get(f) is not None for f in ("task", "start date", "end date", "duration")):
                    continue
                schedule_row = {
                    "task": row_data.get("task"),
                    "start_date": row_data.get("start date"),
                    "end_date": row_data.get("end date"),
                    "duration": row_data.get("duration"),
                    "wbs": row_data.get("wbs"),
                    "predecessors": row_data.get("predecessors"),
                }
                if include_evidence:
                    schedule_row.update({
                        "source_locator": f"{sheet.title}!{row_index}",
                        "source_activity_id": row_data.get("activity id"),
                        "source_milestone_id": row_data.get("milestone id"),
                        "wbs_node_id": row_data.get("wbs node id"),
                    })
                if calculated:
                    schedule_row["recalculated_fields"] = calculated
                if merged and include_evidence:
                    schedule_row["merged_from"] = merged
                schedule_data.append(schedule_row)
            schedule_data.coverage = self._coverage(formula_workbook or workbook, sheet, evaluator, [])
            return schedule_data

        except ExcelParsingError:
            raise
        except (InvalidFileException, FileNotFoundError) as e:
            raise ExcelParsingError(f"Failed to open or read Excel file: {e}")
        except Exception as e:
            raise ExcelParsingError(
                f"An unexpected error occurred during Excel schedule parsing: {e}"
            )
        finally:
            workbook_to_close = locals().get("workbook")
            if workbook_to_close is not None and hasattr(workbook_to_close, "close"):
                workbook_to_close.close()
            formula_to_close = locals().get("formula_workbook")
            if formula_to_close is not None and hasattr(formula_to_close, "close"):
                formula_to_close.close()

    @staticmethod
    def _schedule_header_aliases(*, include_evidence: bool = False) -> dict[str, set[str]]:
        aliases = {
            "task": {"task", "actividad", "tarea", "activity", "name"},
            "start date": {"start date", "start", "inicio", "comienzo", "fecha inicio", "fecha de inicio"},
            "end date": {"end date", "finish date", "finish", "end", "fin", "termino", "fecha fin", "fecha de fin"},
            "duration": {"duration", "duration days", "duracion"},
            "wbs": {"wbs", "wbs code"},
            "predecessors": {"predecessors", "predecesoras"},
        }
        if include_evidence:
            # The extra ID aliases must NOT alter legacy header resolution.
            aliases.update({
                "activity id": {"activity id", "id actividad", "activity code"},
                "milestone id": {"milestone id", "id hito"},
                "wbs node id": {"wbs node id", "id nodo wbs", "id wbs"},
            })
        return aliases

    @classmethod
    def _find_schedule_headers(
        cls, sheet: Any, *, include_evidence: bool = False
    ) -> tuple[int | None, list[str]]:
        aliases = cls._schedule_header_aliases(include_evidence=include_evidence)
        required = {"task", "start date", "end date"}

        for row_index, row in enumerate(sheet.iter_rows(values_only=True), start=1):
            canonical_headers = cls._canonicalize_headers(row, aliases)
            if required.issubset(set(canonical_headers)):
                return row_index, canonical_headers

        first_row: Any = getattr(sheet, "__getitem__", lambda _: [])(1)
        fallback_headers = [
            getattr(cell, "value", cell) if cell is not None else "" for cell in first_row
        ]
        fallback_canonical_headers = cls._canonicalize_headers(fallback_headers, aliases)
        if required.issubset(set(fallback_canonical_headers)):
            return 1, fallback_canonical_headers

        return None, []

    async def parse_budget(
        self, file_path: Path, *, include_evidence: bool = False,
        source_bytes: bytes | None = None, route_forecast_upload: bool = False,
    ) -> list[dict[str, Any]]:
        """Run synchronous openpyxl parsing and resource cleanup off the event loop."""
        return await asyncio.to_thread(
            self._parse_budget_sync, file_path, include_evidence=include_evidence,
            source_bytes=source_bytes, route_forecast_upload=route_forecast_upload,
        )

    def _parse_budget_sync(
        self, file_path: Path, *, include_evidence: bool = False,
        source_bytes: bytes | None = None, route_forecast_upload: bool = False,
    ) -> list[dict[str, Any]]:
        """
        Parses budget data from a standard Excel file format.

        Selects a worksheet by budget headers. Item and total are required;
        quantity and unit price are optional for amount-only budgets.

        Args:
            file_path: The path to the Excel file (.xlsx).
            include_evidence: Include revision-local source locators and raw numeric
                cell provenance for the verified BudgetRowEvidence extraction case.
                Clean literal rows preserve the legacy shape; recalculated fields
                carry provenance in both modes. This flag does not verify revision hashes.

        Returns:
            A list of dictionaries, where each dictionary represents a budget line item.

        Raises:
            ExcelParsingError: If the file cannot be opened or does not match the expected format.
        """
        try:
            if source_bytes is not None and not include_evidence:
                raise ExcelParsingError("Source byte snapshot requires evidence mode")
            workbook = openpyxl.load_workbook(
                BytesIO(source_bytes) if source_bytes is not None else file_path,
                data_only=True,
                keep_links=False,
            )
            sheet, header_row_index, headers = self._select_sheet(workbook, self._find_budget_headers, set(self._budget_header_aliases()))
            # Inspect the formula-bearing cells separately in both modes.
            # Cached values are NOT proof that Excel recalculated a formula for
            # these immutable bytes. Never record stale cache as trusted amounts.
            formula_workbook = (
                openpyxl.load_workbook(
                    BytesIO(source_bytes) if source_bytes is not None else file_path,
                    data_only=False,
                    keep_links=False,
                )
            )
            formula_sheet = (formula_workbook[sheet.title] if isinstance(sheet.title, str) else formula_workbook.active) if formula_workbook is not None else None
            if formula_sheet is None:
                raise ExcelParsingError(
                    "Formula workbook unavailable for verified budget evidence"
                )
            # Both parsing modes use the original formula-bearing worksheet.
            evidence_formula_sheet = (
                formula_sheet if formula_sheet is not None else sheet
            )

            if header_row_index is None:
                expected_headers = ["item", "total"]
                accepted_aliases = "; ".join(
                    f"{canonical}: {', '.join(sorted(aliases))}"
                    for canonical, aliases in self._budget_header_aliases().items()
                )
                raise ExcelParsingError(
                    "Missing one or more required headers: "
                    f"{', '.join(expected_headers)}. Accepted aliases: {accepted_aliases}"
                )

            # Formula-derived cached header labels never authorize source columns.
            for column_index in range(1, len(headers) + 1):
                if evidence_formula_sheet.cell(row=header_row_index, column=column_index).data_type == "f":
                    raise ExcelParsingError(
                        "Unverified formula-derived budget header at "
                        f"{sheet.title}!{header_row_index} column {column_index}"
                    )

            if include_evidence:
                # A canonical evidence field must have ONE unambiguous source
                # column. Dict construction would otherwise silently drop one
                # of two columns (e.g. Total Net / Total Gross).
                consumed = {
                    "item", "quantity", "unit price", "total", "unit",
                    "currency", "tax basis", "wbs node id",
                }
                evidence_headers = [h for h in headers if h in consumed]
                duplicate_headers = {
                    h for h in evidence_headers if evidence_headers.count(h) > 1
                }
                if duplicate_headers:
                    raise ExcelParsingError(
                        "Duplicate canonical budget evidence columns: "
                        + ", ".join(sorted(duplicate_headers))
                    )

            raw_headers = [
                sheet.cell(row=header_row_index, column=i).value
                for i in range(1, len(headers) + 1)
            ]
            minimal = not {"quantity", "unit price"}.intersection(headers)
            if route_forecast_upload and minimal and any(
                self._normalize_header(label) in FORECAST_AMOUNT_HEADERS for label in raw_headers
            ):
                raise ForecastBudgetUpload("Amount-only forecast requires the strict budget parser")
            header_currencies = self._budget_header_currencies(headers, raw_headers)
            header_currency = next(iter(header_currencies)) if len(header_currencies) == 1 else None
            warnings: list[str] = []
            row_currencies: list[Any] = []
            evaluator = _FormulaEvaluator(formula_workbook or workbook)
            fields = {"item", "quantity", "unit price", "total", "unit", "currency", "tax basis", "wbs node id"}
            anchors = self._merged_anchors(evidence_formula_sheet, header_row_index, headers, {"item", "unit", "currency", "tax basis", "wbs node id"})
            budget_data: BudgetRows = BudgetRows()
            budget_data.currencies.update(header_currencies)
            for row_index, row in enumerate(
                sheet.iter_rows(min_row=header_row_index + 1, values_only=True),
                start=header_row_index + 1,
            ):
                row_data, calculated, merged = self._row_values(
                    sheet, evidence_formula_sheet, evaluator, headers, row, row_index, anchors,
                    {"quantity", "unit price", "total"}, fields, include_evidence=include_evidence, family="budget",
                )
                if not any(value is not None and value != "" for value in row_data.values()):
                    continue
                row_currency_label = row_data.get("currency")
                if header_currency and not row_currency_label:
                    # A currency printed in an amount or its number format overrides
                    # the header default when unambiguous. Conflicting markers within
                    # a single row still fail closed in evidence mode.
                    markers: set[str] = set()
                    for field in ("unit price", "total"):
                        if field in headers:
                            cell = evidence_formula_sheet.cell(row_index, headers.index(field) + 1)
                            markers.update(self._row_currency_markers(row_data.get(field), cell.number_format))
                    row_currency_label = next(iter(markers)) if len(markers) == 1 else header_currency
                    row_data["currency"] = row_currency_label
                if isinstance(row_currency_label, str) and row_currency_label.strip():
                    budget_data.currencies.add(row_currency_label.strip().upper())
                stated_total = self._extract_declared_total(row_data)
                if stated_total is not None:
                    if include_evidence:
                        total_col = headers.index("total") + 1
                        self._require_budget_currency_consistency(
                            row_data.get("total"), row_data.get("currency"),
                            locator=f"{sheet.title}!{row_index} (total)",
                            number_format=evidence_formula_sheet.cell(row=row_index, column=total_col).number_format,
                        )
                    budget_data.stated_total = stated_total
                    declared_locator = f"{sheet.title}!{row_index}"
                    budget_data.stated_total_locator = declared_locator
                    budget_data.declared_total_rows.append(
                        {
                            "source_locator": declared_locator,
                            "kind": "declared_total",
                            "item": str(row_data.get("item") or "").strip(),
                            "total": stated_total,
                            "currency": (
                                str(row_data.get("currency")).strip().upper()
                                if isinstance(row_data.get("currency"), str) and str(row_data.get("currency")).strip()
                                else None
                            ),
                        }
                    )
                    if calculated:
                        budget_data.declared_total_rows[-1]["recalculated_fields"] = calculated
                    continue
                quantity: float | Decimal | None
                unit_price: float | Decimal | None
                total: float | Decimal | None
                if include_evidence:
                    # The column currency is the only authoritative row
                    # denomination. A numeric cell's optional currency symbol
                    # must agree with it; stripping it first could turn $100
                    # into seemingly verified EUR 100, or hide EUR 100 USD.
                    row_currency = row_data.get("currency")
                    for monetary_field in ("unit price", "total"):
                        if monetary_field not in headers:
                            continue
                        column_index = headers.index(monetary_field) + 1
                        number_format = evidence_formula_sheet.cell(
                            row=row_index, column=column_index
                        ).number_format
                        self._require_budget_currency_consistency(
                            row_data.get(monetary_field),
                            row_currency,
                            locator=f"{sheet.title}!{row_index} ({monetary_field})",
                            number_format=number_format,
                        )
                    # Evidence MUST use original cell values, not the lossy
                    # float-normalization used by the legacy analysis parser.
                    quantity = self._coerce_budget_decimal(row_data.get("quantity"))
                    unit_price = self._coerce_budget_decimal(row_data.get("unit price"))
                    total = self._coerce_budget_decimal(row_data.get("total"))
                else:
                    quantity = self._coerce_budget_number(row_data.get("quantity"))
                    unit_price = self._coerce_budget_number(row_data.get("unit price"))
                    total = self._coerce_budget_number(row_data.get("total"))
                # Skip structural chapter/section subtotal rows. In a hierarchical
                # budget (presupuesto por capítulos) chapters carry a rolled-up total
                # with no quantity or unit price; emitting them as line items would
                # double-count against their own leaf partidas. A genuine line item
                # has a measured quantity and/or a unit price.
                if quantity is None and unit_price is None:
                    label = self._normalize_header(row_data.get("item"))
                    if (not minimal or total is None or not label
                            or re.match(r"^(?:subtotal|sub total|chapter|capitulo|cap|section|seccion|total (?:chapter|capitulo|section|seccion))\b", label)):
                        continue
                unit_raw = row_data.get("unit")
                unit_value = (
                    str(unit_raw).strip()
                    if unit_raw is not None and str(unit_raw).strip()
                    else None
                )
                budget_row = {
                    "item": row_data.get("item"),
                    "quantity": quantity,
                    "unit_price": unit_price,
                    "total": total,
                    "unit": unit_value,
                    "category": self._infer_budget_category(
                        row_data.get("item"), unit_value
                    ),
                }
                if include_evidence:
                    budget_row.update(self._row_currency_warning(header_currency, row_data.get("currency")))
                    budget_row.update(
                        {
                            "currency": row_data.get("currency"),
                            "tax_basis": row_data.get("tax basis"),
                            "wbs_node_id": row_data.get("wbs node id"),
                            "source_locator": f"{sheet.title}!{row_index}",
                            "numeric_provenance": {
                                field: (f"recalculated:{calculated[field]['formula']} => {row_data.get(field)!r}"
                                        if field in calculated else repr(row_data.get(field)))
                                for field in ("quantity", "unit price", "total")
                            },
                        }
                    )
                if calculated:
                    budget_row["recalculated_fields"] = calculated
                if merged and include_evidence:
                    budget_row["merged_from"] = merged
                row_currencies.append(row_data.get("currency"))
                budget_data.append(budget_row)
            if len(budget_data.currencies) > 1:
                warnings.append("mixed_budget_currencies")
                # Keep the actual declared rows as observations, not an aggregate authority.
                for total_row in budget_data.declared_total_rows:
                    total_row["declared_currency"] = total_row["currency"]
                    total_row["currency"] = None  # mixed aggregate is not comparable
                    total_row["warnings"] = ["mixed_budget_currencies"]
                if not include_evidence:
                    for row, currency in zip(budget_data, row_currencies, strict=True):
                        row["currency"] = currency
                budget_data.stated_total = None
                budget_data.stated_total_locator = None
            budget_data.coverage = self._coverage(formula_workbook or workbook, sheet, evaluator, warnings)
            return budget_data

        except ExcelParsingError:
            raise
        except (InvalidFileException, FileNotFoundError) as e:
            raise ExcelParsingError(f"Failed to open or read Excel file: {e}")
        except Exception as e:
            raise ExcelParsingError(
                f"An unexpected error occurred during Excel budget parsing: {e}"
            )
        finally:
            workbook_to_close = locals().get("workbook")
            if workbook_to_close is not None and hasattr(workbook_to_close, "close"):
                workbook_to_close.close()
            formula_to_close = locals().get("formula_workbook")
            if formula_to_close is not None and hasattr(formula_to_close, "close"):
                formula_to_close.close()

    @staticmethod
    def _row_currency_warning(header_currency: str | None, row_currency: Any) -> dict[str, list[str]]:
        """Visible, row-level warning when a row states a currency other than the single header currency.

        Mixed currencies WARN (the file is never rejected): the row keeps its own currency and its amounts untouched
        (no conversion); the aggregate is handled separately as "not comparable". Clean rows get no key at all.
        """
        if not header_currency or not isinstance(row_currency, str) or not row_currency.strip():
            return {}
        if row_currency.strip().upper() == header_currency.strip().upper():
            return {}
        return {"warnings": ["row_currency_differs_from_header"]}

    @staticmethod
    def _budget_header_currencies(headers: list[str], originals: list[Any]) -> set[str]:
        """Only literal monetary-column denominations, never the project default."""
        currencies: set[str] = set()
        for header, original in zip(headers, originals, strict=True):
            if header in {"unit price", "total"} and isinstance(original, str):
                # Do not strip the parenthetical qualifier before extracting currency.
                currencies.update(
                    match.upper() for match in re.findall(
                        r"(?<![A-Za-z])(?:EUR|USD|GBP|INR|JPY|CHF|CAD|AUD)(?![A-Za-z])",
                        original, re.I,
                    )
                )
                if "€" in original:
                    currencies.add("EUR")
                if "£" in original:
                    currencies.add("GBP")
                if "$" in original and not re.search(r"\b(?:CAD|AUD)\b", original, re.I):
                    currencies.add("USD")
        return currencies

    @staticmethod
    def _budget_header_aliases() -> dict[str, set[str]]:
        return {
            "item": {
                "item",
                "description",
                "concept",
                "partida",
                "descripción",
                "descripcion",
                "concepto",
                "código",
                "codigo",
                "capítulo",
                "capitulo",
            },
            "quantity": {
                "quantity",
                "qty",
                "cantidad",
                "medición",
                "medicion",
                "cant",
                "cant.",
                "uds",
                "ud",
                "unidades",
            },
            "unit price": {
                "unit price",
                "precio unitario",
                "precio",
                "p. unitario",
                "precio ud",
                "precio/ud",
                "importe unitario",
                "coste unitario",
            },
            "total": {
                "total",
                "importe",
                "importe total",
                "amount",
                "total amount",
                "total partida",
                "subtotal",
                "coste",
            },
            # Optional unit-of-measure column (not in `required`). Kept distinct
            # from `quantity` ("ud"/"uds"/"unidades") and `unit price` ("precio
            # unitario"); most-specific-alias-wins keeps "PRECIO UNIT." as price.
            "unit": {
                "unit",
                "unidad",
                "u.m.",
                "u. m.",
                "uom",
                "medida",
                "unidad de medida",
            },
            "currency": {"currency", "moneda", "divisa"},
            "tax basis": {"tax basis", "base fiscal", "impuestos", "tax"},
            "wbs node id": {"wbs node id", "wbs id", "id wbs"},
        }

    @classmethod
    def _infer_budget_category(cls, name: Any, unit: str | None) -> str | None:
        """Best-effort BOM category (a BOMCategory value) from unit + item name.

        Time-priced rows (``mes``, ``mes/h``, ``día``, ``h``) and personnel names
        are labor/rental -> ``"service"``; equipment nouns -> ``"equipment"``;
        measured goods -> ``"material"``. Returns ``None`` when undecidable (e.g.
        ``"gl"`` lump-sum, ``"%"`` overhead). Heuristic; no external dependency.
        """
        unit_tokens = set(cls._normalize_header(unit).split()) if unit else set()
        name_norm = cls._normalize_header(name)
        if unit_tokens & _TIME_UNIT_TOKENS or any(
            kw in name_norm for kw in _LABOR_NAME_TOKENS
        ):
            return "service"
        if any(kw in name_norm for kw in _EQUIPMENT_NAME_TOKENS):
            return "equipment"
        if unit_tokens & _MATERIAL_UNIT_TOKENS:
            return "material"
        return None

    @classmethod
    def _find_budget_headers(cls, sheet: Any) -> tuple[int | None, list[str]]:
        aliases = cls._budget_header_aliases()
        required = {"item", "total"}

        for row_index, row in enumerate(sheet.iter_rows(values_only=True), start=1):
            canonical_headers = cls._canonicalize_headers(row, aliases)
            if required.issubset(set(canonical_headers)):
                return row_index, canonical_headers

        first_row: Any = getattr(sheet, "__getitem__", lambda _: [])(1)
        fallback_headers = [
            getattr(cell, "value", cell) if cell is not None else "" for cell in first_row
        ]
        fallback_canonical_headers = cls._canonicalize_headers(fallback_headers, aliases)
        if required.issubset(set(fallback_canonical_headers)):
            return 1, fallback_canonical_headers

        return None, []

    @staticmethod
    def _normalize_header(value: Any) -> str:
        """Normalize a header cell for tolerant matching.

        Lowercases, strips accents, drops parenthetical qualifiers (e.g. ``(€)``,
        ``(Semana)``, ``(días)``), and reduces any punctuation/currency/symbols to
        single spaces. This lets real-world headers like ``PRECIO UNIT. (€)`` or
        ``Inicio (Semana)`` match their canonical aliases (``precio``, ``inicio``).
        """
        if value is None:
            return ""
        text = unicodedata.normalize("NFKD", str(value))
        text = "".join(ch for ch in text if not unicodedata.combining(ch)).lower()
        text = re.sub(r"\([^)]*\)", " ", text)  # drop parenthetical qualifiers
        text = re.sub(r"[^a-z0-9]+", " ", text)  # currency/punctuation -> space
        return " ".join(text.split())

    @classmethod
    def _match_canonical(cls, header_norm: str, aliases: dict[str, set[str]]) -> str | None:
        """Return the canonical column for a normalized header, or ``None``.

        A header matches an alias when every token of the (normalized) alias is
        present in the header's tokens (subset match), so ``importe (€)`` matches
        ``importe`` and ``precio unit. (€)`` matches ``precio``. When several
        aliases match, the most specific one wins (more tokens, then longer),
        which keeps ``importe unitario`` (unit price) from being read as ``importe``
        (total). Iteration is sorted so ties resolve deterministically.
        """
        if not header_norm:
            return None
        if header_norm == "id" and "activity id" in aliases:
            return "activity id"
        header_tokens = set(header_norm.split())
        best_score: tuple[int, int] = (0, 0)
        best_canonical: str | None = None
        for canonical, accepted in aliases.items():
            for alias in sorted(accepted):
                alias_tokens = cls._alias_tokens_if_matching(alias, header_norm, header_tokens)
                if alias_tokens is None:
                    continue
                score = (len(alias_tokens), len("".join(alias_tokens)))
                if score > best_score:
                    best_score = score
                    best_canonical = canonical
        return best_canonical

    @classmethod
    def _alias_tokens_if_matching(
        cls, alias: str, header_norm: str, header_tokens: set[str]
    ) -> list[str] | None:
        """Tokens of ``alias`` when it matches the header, else ``None``.

        B1's short aliases ("start"/"finish"/"end") only match the WHOLE header: as a token subset they would also
        swallow day OFFSETS such as ``start_day`` / ``finish_day`` and collide with the real date columns (the
        original Gate-0 schedule carries both).
        """
        if alias in _EXACT_ONLY_ALIASES and header_norm != alias:
            return None
        alias_tokens = cls._normalize_header(alias).split()
        if alias_tokens and all(tok in header_tokens for tok in alias_tokens):
            return alias_tokens
        return None

    @classmethod
    def _canonicalize_headers(cls, row: Any, aliases: dict[str, set[str]]) -> list[str]:
        canonical: list[str] = []
        for value in row:
            header_norm = cls._normalize_header(value)
            match = cls._match_canonical(header_norm, aliases)
            canonical.append(match if match is not None else header_norm)
        return canonical

    @staticmethod
    def _budget_has_conditional_number_format(number_format: str) -> bool:
        """Detect actual Excel numeric conditions, not quoted/escaped text.

        A conditional section such as [>=100] can override the usual
        positive/negative/zero ordering. We do not interpret this in verified
        evidence mode: fail closed instead of attesting the wrong currency.
        The legacy budget parser never calls this evidence-only guard.
        """
        quoted = False
        escaped = False
        directive: list[str] | None = None
        for char in number_format:
            if escaped:
                if directive is not None:
                    directive.append(char)
                escaped = False
            elif char in "_*" and not quoted and directive is None:
                # _x (spacer) and *x (fill) consume x: _" is never a quote.
                escaped = True
            elif char == "\\" and not quoted:
                escaped = True
            elif char == '"':
                quoted = not quoted
            elif quoted:
                continue
            elif char == "[":
                directive = []
            elif char == "]" and directive is not None:
                if re.match(r"^\s*(?:>=|<=|>|<|=)", "".join(directive)):
                    return True
                directive = None
            elif directive is not None:
                directive.append(char)
        return False

    @staticmethod
    def _budget_format_displayed_text(number_format: str) -> str:
        """Return the literal text an Excel format section displays.

        Bracket directives ([Red], [>=100]) are Excel metadata, not units, but
        only when unquoted and unescaped: "[JPY]" and \\[JPY] display JPY.
        Escaped letters (\\J\\P\\Y) and adjacent quoted spans ("J""P""Y") are
        joined; _x is a spacer that displays nothing and *x fills with x.
        """
        displayed: list[str] = []
        quoted = False
        in_directive = False
        pending = ""
        for char in number_format:
            if pending:
                if pending != "_":
                    displayed.append(char)
                pending = ""
            elif char == '"':
                quoted = not quoted
            elif quoted:
                displayed.append(char)
            elif in_directive:
                in_directive = char != "]"
            elif char in "\\_*":
                pending = char
            elif char == "[":
                in_directive = True
            else:
                displayed.append(char)
        return "".join(displayed)

    @staticmethod
    def _budget_numeric_format_sections(value: Any, number_format: str) -> str:
        """Select the applicable numeric Excel format section by value sign.

        Excel permits [positive;negative;zero;text] sections (or shorter
        variants). Currency markers from an inapplicable numeric section must
        not be used to attest or reject the actual displayed denomination.
        Split only at real semicolons, not within quotes, escapes or brackets.
        """
        if not isinstance(value, (int, float, Decimal)):
            return number_format
        sections: list[str] = []
        current: list[str] = []
        quoted = False
        escaped = False
        bracket_depth = 0
        for char in number_format:
            if escaped:
                current.append(char)
                escaped = False
            elif not quoted and (
                char == "\\" or (char in "_*" and not bracket_depth)
            ):
                # \x escapes x; _x (spacer) and *x (fill) consume x as well.
                current.append(char)
                escaped = True
            elif char == '"':
                current.append(char)
                quoted = not quoted
            elif char == "[" and not quoted:
                current.append(char)
                bracket_depth += 1
            elif char == "]" and not quoted and bracket_depth:
                current.append(char)
                bracket_depth -= 1
            elif char == ";" and not quoted and not bracket_depth:
                sections.append("".join(current))
                current = []
            else:
                current.append(char)
        sections.append("".join(current))
        if len(sections) > 4:
            return number_format
        if value < 0 and len(sections) >= 2:
            return sections[1]
        if value == 0 and len(sections) >= 3:
            return sections[2]
        return sections[0]

    @staticmethod
    def _row_currency_markers(value: Any, number_format: str) -> set[str]:
        """Recognize explicit supported money markers before applying header default."""
        fmt = ExcelFileParser._budget_numeric_format_sections(value, number_format)
        directives = " ".join(part.split("-", 1)[0] for part in re.findall(r"\[\$([^\]]*)\]", fmt))
        displayed = ExcelFileParser._budget_format_displayed_text(re.sub(r"\[\$[^\]]*\]", "", fmt))
        text = f"{value if isinstance(value, str) else ''} {directives} {displayed}"
        codes = {"€": "EUR", "$": "USD", "£": "GBP"}
        return {codes.get(marker, marker.upper()) for marker in re.findall(
            r"(?<![A-Za-z])(?:EUR|USD|GBP)(?![A-Za-z])|[€$£]", text, re.I
        )}

    @staticmethod
    def _require_budget_currency_consistency(
        value: Any, currency: Any, *, locator: str, number_format: str = ""
    ) -> None:
        """Reject conflicting currency markers in both source text and XLSX formats.

        A source SHA authenticates Excel number formats as well as stored values.
        Generic locale codes (such as [$-409]) are not currency denominations.
        """
        if ExcelFileParser._budget_has_conditional_number_format(number_format):
            raise ExcelParsingError(
                f"Conditional Excel number format unsupported for budget evidence at {locator}"
            )
        number_format = ExcelFileParser._budget_numeric_format_sections(
            value, number_format
        )
        currency_pattern = r"(?<![A-Za-z])(?:EUR|USD|GBP)(?![A-Za-z])|[€$£]"
        markers = re.findall(
            currency_pattern, value if isinstance(value, str) else "", flags=re.I
        )
        # Localized currency formats include the currency marker inside a
        # bracket directive. Locale-only directives contain no currency marker.
        for directive in re.findall(r"\[\$([^\]]*)\]", number_format):
            symbol = directive.split("-", 1)[0].strip()
            if symbol:
                found = re.findall(currency_pattern, symbol, flags=re.I)
                if not found:
                    raise ExcelParsingError(
                        f"Unsupported budget currency format marker at {locator}"
                    )
                markers.extend(found)
        remaining_format = re.sub(r"\[\$[^\]]*\]", "", number_format)
        # A quoted or literal uppercase three-letter monetary label must not
        # silently change the declared EUR/USD/GBP denomination. Fail closed
        # on ambiguous unsupported labels, including "JPY" and "INR".
        format_literals = ExcelFileParser._budget_format_displayed_text(
            remaining_format
        )
        iso_labels = re.findall(
            r"(?<![A-Za-z])[A-Z]{3}(?![A-Za-z])", format_literals
        )
        if any(code not in {"EUR", "USD", "GBP"} for code in iso_labels):
            raise ExcelParsingError(
                f"Unsupported budget currency format marker at {locator}"
            )
        # Unicode currency symbols outside our supported EUR/USD/GBP scope
        # must never be mistaken for a currency-free numeric format.
        if any(
            unicodedata.category(char) == "Sc" and char not in "€$£"
            for char in number_format
        ):
            raise ExcelParsingError(
                f"Unsupported budget currency format marker at {locator}"
            )
        markers.extend(re.findall(currency_pattern, remaining_format, flags=re.I))
        if not markers:
            return
        codes = {"€": "EUR", "$": "USD", "£": "GBP"}
        identified = [codes.get(token, token.upper()) for token in markers]
        declared = str(currency).strip().upper() if currency is not None else ""
        if not declared or any(token != declared for token in identified):
            raise ExcelParsingError(
                f"Budget currency marker conflicts with row currency at {locator}"
            )

    @staticmethod
    def _coerce_budget_decimal(value: Any) -> Decimal | None:
        """Parse a source cell as Decimal without any intermediate float conversion.

        Applies the established ES/EN separator heuristic while retaining all
        decimal digits from text cells; an XLSX binary-float cell has only the
        precision already encoded by the original workbook.
        """
        if value is None or isinstance(value, bool):
            return None
        if isinstance(value, (int, float, Decimal)):
            try:
                decimal = Decimal(str(value))
                return decimal if decimal.is_finite() else None
            except InvalidOperation:
                return None
        if not isinstance(value, str):
            return None
        source = value.strip()
        if not source:
            return None
        # Accept ONLY explicit currency labels, not arbitrary text. Deleting
        # unsupported characters silently turned "1e3" into "13".
        source = re.sub(r"\s*(?:EUR|USD|GBP|€|\$|£)\s*$", "", source, flags=re.I).strip()
        source = re.sub(r"^(?:EUR|USD|GBP|€|\$|£)\s*", "", source, flags=re.I).strip()
        accounting_negative = source.startswith("(") and source.endswith(")")
        if accounting_negative:
            source = source[1:-1].strip()
        if not re.fullmatch(r"-?[0-9]+(?:[.,][0-9]+)*", source):
            raise ExcelParsingError("Unsupported verified budget numeric syntax")
        if accounting_negative and source.startswith("-"):
            raise ExcelParsingError("Ambiguous accounting negative")
        if "," in source and "." in source:
            # Both separators require explicit thousands grouping to
            # disambiguate the decimal separator.
            if re.fullmatch(r"-?[0-9]{1,3}(?:\.[0-9]{3})+,[0-9]{1,}", source):
                normalized = source.replace(".", "").replace(",", ".")
            elif re.fullmatch(r"-?[0-9]{1,3}(?:,[0-9]{3})+\.[0-9]{1,}", source):
                normalized = source.replace(",", "")
            else:
                raise ExcelParsingError("Ambiguous mixed budget numeric separators")
        elif "," in source:
            if source.count(",") > 1:
                if not re.fullmatch(r"-?[0-9]{1,3}(?:,[0-9]{3}){2,}", source):
                    raise ExcelParsingError("Ambiguous budget number grouping")
                normalized = source.replace(",", "")
            else:
                _, fractional = source.split(",", 1)
                if len(fractional) >= 3:
                    raise ExcelParsingError(
                        "Ambiguous single-comma decimal in verified budget evidence"
                    )
                normalized = source.replace(",", ".")
        elif "." in source:
            if source.count(".") > 1:
                if not re.fullmatch(r"-?[0-9]{1,3}(?:\.[0-9]{3}){2,}", source):
                    raise ExcelParsingError("Ambiguous budget number grouping")
                normalized = source.replace(".", "")
            else:
                _, fractional = source.split(".", 1)
                if len(fractional) == 3:
                    raise ExcelParsingError(
                        "Ambiguous single-dot decimal in verified budget evidence"
                    )
                normalized = source
        else:
            normalized = source
        if accounting_negative:
            normalized = "-" + normalized
        try:
            decimal = Decimal(normalized)
            return decimal if decimal.is_finite() else None
        except InvalidOperation:
            return None

    @staticmethod
    def _coerce_budget_number(value: Any) -> float | None:
        if value is None:
            return None
        if isinstance(value, (int, float)):
            return float(value)
        if isinstance(value, Number):
            return float(cast(float, value))
        if not isinstance(value, str):
            return None

        text = value.strip()
        if not text:
            return None

        cleaned = re.sub(r"[^0-9,.\-]", "", text)
        if cleaned in {"", "-", ".", ","}:
            return None

        if "," in cleaned and "." in cleaned:
            if cleaned.rfind(",") > cleaned.rfind("."):
                normalized = cleaned.replace(".", "").replace(",", ".")
            else:
                normalized = cleaned.replace(",", "")
        elif "," in cleaned:
            left, right = cleaned.rsplit(",", 1)
            if len(right) in {1, 2}:
                normalized = f"{left.replace(',', '')}.{right}"
            else:
                normalized = cleaned.replace(",", "")
        else:
            normalized = cleaned

        try:
            return float(normalized)
        except ValueError:
            return None

    @classmethod
    def _extract_declared_total(cls, row_data: dict[str, Any]) -> float | None:
        item = row_data.get("item")
        quantity = row_data.get("quantity")
        unit_price = row_data.get("unit price")
        total = cls._coerce_budget_number(row_data.get("total"))
        if total is None or quantity not in (None, "") or unit_price not in (None, ""):
            return None
        if not isinstance(item, str):
            return None
        label = item.strip().lower()
        declared_total_labels = (
            "total presupuesto",
            "total budget",
            "total general",
            "total licitacion",
            "total licitación",
            "presupuesto total",
            "grand total",
            "declared total",
        )
        if label == "total" or any(marker in label for marker in declared_total_labels):
            return total
        return None
