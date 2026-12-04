"""Exercise original EPC spreadsheet layouts, without modifying Gate 0 fixtures."""

from decimal import Decimal
from pathlib import Path

import pytest
from openpyxl import Workbook

from src.documents.adapters.parsers.excel_file_parser import (
    BudgetRows,
    ExcelFileParser,
    ExcelParsingError,
)

FIXTURES = Path(__file__).resolve().parents[6] / "evals/fixtures/gate0"


@pytest.mark.asyncio
async def test_gate0_budget_original_cells_and_header_currency() -> None:
    rows = await ExcelFileParser().parse_budget(FIXTURES / "gate0_budget.xlsx", include_evidence=True)
    assert isinstance(rows, BudgetRows)
    assert len(rows) == 22
    assert {row["currency"] for row in rows} == {"EUR"}
    assert rows[-2]["item"] == "Operation & Maintenance year 1"
    assert rows[-2]["wbs_code"] == "8.1"
    assert rows[-2]["source_locator"] == "BoQ!25"
    assert rows[-2]["total"] == Decimal("185000")
    assert rows.stated_total == 15350000
    assert rows.declared_total_rows[0]["source_locator"] == "BoQ!28"
    assert rows.declared_total_rows[0]["currency"] == "EUR"
    assert rows.declared_total_rows[0]["total"] == 15350000


@pytest.mark.asyncio
async def test_gate0_schedule_original_milestone() -> None:
    rows = await ExcelFileParser().parse_schedule(FIXTURES / "gate0_schedule.xlsx", include_evidence=True)
    assert len(rows) == 17
    assert rows[-1]["task"] == "Taking-Over"
    assert rows[-1]["end_date"] == "2028-02-04"
    assert rows[-1]["source_activity_id"] == "A17"
    assert rows[-1]["source_locator"] == "Schedule!18"
    assert rows[-1]["wbs"] == "7.1"


def _xlsx(path: Path, headers: list[str], rows: list[list]) -> Path:
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(headers)
    for row in rows:
        sheet.append(row)
    workbook.save(path)
    workbook.close()
    return path


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("price_header", "total_header", "row_currency"),
    [("Unit price (EUR)", "Total (USD)", None),
     ("Unit price (EUR)", "Total (EUR)", "USD")],
)
async def test_conflicting_header_or_row_currency_rejected(tmp_path: Path, price_header: str, total_header: str, row_currency: str | None) -> None:
    path = _xlsx(tmp_path / "conflict.xlsx", ["Description", "Qty", price_header, total_header, "Currency"], [["Equipment", 1, 10, 10, row_currency]])
    with pytest.raises(ExcelParsingError, match="currency"):
        await ExcelFileParser().parse_budget(path, include_evidence=True)


@pytest.mark.asyncio
async def test_unknown_currency_is_not_inferred_from_one_header(tmp_path: Path) -> None:
    path = _xlsx(tmp_path / "unknown.xlsx", ["Description", "Qty", "Unit price (EUR)", "Total"], [["Equipment", 1, 10, 10], ["Grand Total", None, None, 10]])
    rows = await ExcelFileParser().parse_budget(path, include_evidence=True)
    assert isinstance(rows, BudgetRows)
    assert rows[0]["currency"] is None
    assert rows.declared_total_rows[0]["currency"] is None


@pytest.mark.asyncio
async def test_new_budget_wbs_code_rejects_formula(tmp_path: Path) -> None:
    path = _xlsx(tmp_path / "formula.xlsx", ["WBS code", "Description", "Qty", "Unit price (EUR)", "Total (EUR)"], [["=1+1", "Equipment", 1, 10, 10]])
    with pytest.raises(ExcelParsingError, match="formula"):
        await ExcelFileParser().parse_budget(path, include_evidence=True)


@pytest.mark.asyncio
async def test_ambiguous_schedule_columns_rejected(tmp_path: Path) -> None:
    path = _xlsx(tmp_path / "ambiguous.xlsx", ["Name", "Task", "Start date", "Finish date"], [["A", "B", "2027-01-01", "2027-01-02"]])
    with pytest.raises(ExcelParsingError, match="Duplicate canonical schedule"):
        await ExcelFileParser().parse_schedule(path, include_evidence=True)


@pytest.mark.asyncio
async def test_declared_total_cannot_conflict_with_header_currency(tmp_path: Path) -> None:
    path = _xlsx(tmp_path / "total.xlsx", ["Description", "Qty", "Unit price (EUR)", "Total (EUR)"], [["Equipment", 1, 10, 10], ["Grand Total", None, None, "$10"]])
    with pytest.raises(ExcelParsingError, match="currency"):
        await ExcelFileParser().parse_budget(path, include_evidence=True)


@pytest.mark.asyncio
async def test_extra_currency_qualifier_does_not_infer_denomination(tmp_path: Path) -> None:
    path = _xlsx(tmp_path / "multiple.xlsx", ["Description", "Qty", "Unit price (EUR)", "Total (EUR) (JPY)"], [["Equipment", 1, 10, 10]])
    rows = await ExcelFileParser().parse_budget(path, include_evidence=True)
    assert rows[0]["currency"] is None
