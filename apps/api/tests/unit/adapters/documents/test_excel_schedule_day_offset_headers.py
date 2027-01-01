"""B1 regression: short English aliases must not swallow day-offset columns.

B1 added the short aliases ``start`` / ``finish`` / ``end`` for ES/EN header scanning. With the token-subset matcher
they also matched ``start_day`` / ``finish_day`` (numeric day OFFSETS, not dates), so a schedule that carries BOTH an
offset and a date column (the original Gate-0 schedule) was rejected as "Duplicate canonical schedule evidence
columns". Synthetic bytes only; no contract data.
"""
from __future__ import annotations

from pathlib import Path

import openpyxl
import pytest

from src.documents.adapters.parsers.excel_file_parser import ExcelFileParser, ExcelParsingError

GATE0_SCHEDULE = Path(__file__).resolve().parents[6] / "evals/fixtures/gate0/gate0_schedule.xlsx"


def _schedule(tmp_path: Path, headers: list[str], row: list[object]) -> Path:
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.append(headers)
    sheet.append(row)
    path = tmp_path / "schedule.xlsx"
    book.save(path)
    book.close()
    return path


@pytest.mark.asyncio
async def test_original_gate0_schedule_with_day_offsets_and_dates_is_accepted():
    result = await ExcelFileParser().parse_schedule(GATE0_SCHEDULE, include_evidence=True)
    assert len(result) == 17  # the Gate-0 contract: 17 activities, none dropped or rejected


@pytest.mark.asyncio
async def test_day_offset_columns_are_not_read_as_dates(tmp_path):
    path = _schedule(
        tmp_path,
        ["id", "name", "start_day", "finish_day", "start_date", "finish_date"],
        ["A01", "Works", 0, 60, "2027-03-01", "2027-04-30"],
    )
    [row] = await ExcelFileParser().parse_schedule(path, include_evidence=True)
    assert str(row["start_date"])[:10] == "2027-03-01"  # taken from start_date, not from the 0 offset
    assert str(row["end_date"])[:10] == "2027-04-30"  # taken from finish_date, not from the 60 offset


@pytest.mark.asyncio
@pytest.mark.parametrize("start,end", [("Start", "Finish"), ("Start", "End"), ("Inicio", "Fin"), ("start", "finish")])
async def test_the_short_b1_aliases_still_work_when_the_header_is_exactly_that_word(tmp_path, start, end):
    path = _schedule(tmp_path, ["Task", start, end], ["Works", "2027-03-01", "2027-04-30"])
    [row] = await ExcelFileParser().parse_schedule(path, include_evidence=True)
    assert str(row["start_date"])[:10] == "2027-03-01"
    assert str(row["end_date"])[:10] == "2027-04-30"


@pytest.mark.asyncio
@pytest.mark.parametrize("start,end", [("Start Day", "Finish Day"), ("start_day", "finish_day"), ("Start No.", "End No.")])
async def test_a_header_that_only_contains_start_or_finish_is_not_a_date_column(tmp_path, start, end):
    path = _schedule(tmp_path, ["Task", start, end], ["Works", 0, 60])
    with pytest.raises(ExcelParsingError, match="Missing one or more required headers"):
        await ExcelFileParser().parse_schedule(path, include_evidence=True)  # no real date columns => honestly rejected
