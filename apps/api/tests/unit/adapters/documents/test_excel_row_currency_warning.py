"""A row whose own currency differs from the single header currency is flagged ON THAT ROW; nothing is converted.

Plan decision: mixed currencies WARN, the file is never rejected and no currency is silently converted. The warning must be
visible on the offending row itself (not only in the workbook-level coverage), and clean rows must carry no warning noise.
Synthetic bytes only.
"""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import openpyxl
import pytest

from src.documents.adapters.parsers.excel_file_parser import ExcelFileParser

ROW_WARNING = "row_currency_differs_from_header"


def _budget(tmp_path: Path, rows: list[list[object]], price="Unit price (EUR)", total="Total (EUR)") -> Path:
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.append(["Description", "Qty", price, total, "Currency"])
    for row in rows:
        sheet.append(row)
    path = tmp_path / "budget.xlsx"
    book.save(path)
    book.close()
    return path


@pytest.mark.asyncio
async def test_a_usd_row_under_an_eur_header_is_flagged_on_that_row_and_not_converted(tmp_path):
    path = _budget(tmp_path, [["Works A", 2, 100, 200, "USD"], ["Works B", 1, 50, 50, "EUR"], ["Works C", 1, 10, 10, None]])
    result = await ExcelFileParser().parse_budget(path, include_evidence=True)  # never rejected
    usd = result[0]
    assert usd["warnings"] == [ROW_WARNING]  # visible on the row itself
    assert usd["currency"] == "USD"  # the stated currency is preserved, not replaced by the header's
    assert usd["unit_price"] == Decimal("100")  # no silent conversion of the amounts
    assert usd["total"] == Decimal("200")
    assert usd["source_locator"] == "Sheet!2"  # and the warning is attributable to its source row


@pytest.mark.asyncio
async def test_rows_that_match_the_header_carry_no_warning_at_all(tmp_path):
    path = _budget(tmp_path, [["Works A", 2, 100, 200, "USD"], ["Works B", 1, 50, 50, "EUR"], ["Works C", 1, 10, 10, None]])
    result = await ExcelFileParser().parse_budget(path, include_evidence=True)
    assert "warnings" not in result[1]  # explicit EUR == header EUR
    assert "warnings" not in result[2]  # blank currency inherits the header
    assert result[1]["currency"] == "EUR"
    assert result[2]["currency"] == "EUR"


@pytest.mark.asyncio
async def test_the_workbook_level_mix_is_still_reported_alongside_the_row_warning(tmp_path):
    path = _budget(tmp_path, [["Works A", 2, 100, 200, "USD"], ["Works B", 1, 50, 50, "EUR"]])
    result = await ExcelFileParser().parse_budget(path, include_evidence=True)
    assert {"EUR", "USD"} <= set(result.currencies)
    assert "mixed_budget_currencies" in result.coverage["warnings"]
    assert result[0]["warnings"] == [ROW_WARNING]


@pytest.mark.asyncio
async def test_an_all_eur_budget_has_no_row_warnings_and_no_mix(tmp_path):
    path = _budget(tmp_path, [["Works A", 2, 100, 200, "EUR"], ["Works B", 1, 50, 50, None]])
    result = await ExcelFileParser().parse_budget(path, include_evidence=True)
    assert not any("warnings" in row for row in result)
    assert set(result.currencies) == {"EUR"}
    assert "mixed_budget_currencies" not in result.coverage["warnings"]


@pytest.mark.asyncio
async def test_the_currency_comparison_is_case_and_space_insensitive(tmp_path):
    path = _budget(tmp_path, [["Works A", 2, 100, 200, " eur "], ["Works B", 1, 50, 50, "usd"]])
    result = await ExcelFileParser().parse_budget(path, include_evidence=True)
    assert "warnings" not in result[0]  # " eur " is the header currency
    assert result[1]["warnings"] == [ROW_WARNING]  # "usd" is not
