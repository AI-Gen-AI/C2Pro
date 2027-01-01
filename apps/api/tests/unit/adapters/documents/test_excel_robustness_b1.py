"""TS-UD-DOC-XLS-001: B1 robustness on synthetic workbooks."""
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pytest
from openpyxl import Workbook

from src.documents.adapters.parsers.excel_file_parser import ExcelFileParser, ExcelParsingError

FIXTURES = Path(__file__).resolve().parents[6] / 'evals' / 'fixtures' / 'robustness'

@pytest.mark.asyncio
async def test_budget_formula():
    rows = await ExcelFileParser().parse_budget(FIXTURES / 'b1_budget_formulas.xlsx', include_evidence=True)
    assert rows[0]['total'] == Decimal('120')
    assert rows[0]['recalculated_fields']['total']['formula'] == '=B2*C2'
    assert rows.stated_total == 120

@pytest.mark.asyncio
async def test_budget_merged_and_other_sheet():
    rows = await ExcelFileParser().parse_budget(FIXTURES / 'b1_budget_merged.xlsx', include_evidence=True)
    assert [r['source_locator'] for r in rows] == ['Budget!2', 'Budget!3']
    assert [r['item'] for r in rows] == ['Cable', 'Cable']

@pytest.mark.asyncio
async def test_budget_concept_amount_chapters():
    rows = await ExcelFileParser().parse_budget(FIXTURES / 'b1_budget_concept_amount.xlsx', include_evidence=True)
    assert [r['total'] for r in rows] == [Decimal('50'), Decimal('70')]
    assert all(r['quantity'] is None and r['unit_price'] is None for r in rows)
    assert rows.stated_total == 120

@pytest.mark.asyncio
async def test_budget_mixed_currency():
    rows = await ExcelFileParser().parse_budget(FIXTURES / 'b1_budget_mixed_currency.xlsx', include_evidence=True)
    assert [r['currency'] for r in rows] == ['EUR', 'USD']
    assert rows.currencies == {'EUR', 'USD'}
    assert 'mixed_budget_currencies' in rows.coverage['warnings']
    assert rows.stated_total is None

@pytest.mark.asyncio
async def test_schedule_formula():
    rows = await ExcelFileParser().parse_schedule(FIXTURES / 'b1_schedule_formulas.xlsx', include_evidence=True)
    assert rows[0]['end_date'] == datetime(2026, 1, 8)
    assert rows[0]['recalculated_fields']['end date']['status'] == 'recalculated'

@pytest.mark.asyncio
async def test_schedule_text_dates():
    rows = await ExcelFileParser().parse_schedule(FIXTURES / 'b1_schedule_text_dates.xlsx', include_evidence=True)
    assert rows[0]['start_date'] == '2026-01-01'
    assert rows[0]['source_locator'] == 'Cronograma!2'

@pytest.mark.asyncio
async def test_bad_formula_never_uses_cache(tmp_path):
    book = Workbook()
    sheet = book.active
    sheet.append(['Item', 'Quantity', 'Unit Price', 'Total'])
    sheet.append(['Cable', 2, 60, '=1/0'])
    path = tmp_path / 'bad.xlsx'
    book.save(path)
    with pytest.raises(ExcelParsingError, match='formula'):
        await ExcelFileParser().parse_budget(path, include_evidence=True)

@pytest.mark.asyncio
async def test_formula_cross_sheet_and_stale_cache(tmp_path):
    from zipfile import ZipFile
    book = Workbook()
    sheet = book.active
    sheet.append(['Item', 'Quantity', 'Unit Price', 'Total'])
    sheet.append(['Cable', 2, '=Rates!A1', '=B2*C2'])
    book.create_sheet('Rates')['A1'] = 60
    path = tmp_path / 'formula.xlsx'
    book.save(path)
    stale = tmp_path / 'stale.xlsx'
    with ZipFile(path) as source, ZipFile(stale, 'w') as dest:
        for name in source.namelist():
            value = source.read(name)
            if name == 'xl/worksheets/sheet1.xml':
                value = value.replace(b'<v></v>', b'<v>99999</v>')
            dest.writestr(name, value)
    rows = await ExcelFileParser().parse_budget(stale, include_evidence=True)
    assert rows[0]['total'] == Decimal('120')
    assert rows[0]['unit_price'] == Decimal('60')
    assert rows.coverage['recalculated_formula_cells'] == ['Sheet!C2', 'Sheet!D2']
    assert rows.coverage['unprocessed_worksheets'] == ['Rates']

@pytest.mark.asyncio
async def test_relative_schedule_not_fabricated(tmp_path):
    book = Workbook()
    book.active.append(['Actividad', 'Inicio (días)', 'Fin (días)'])
    book.active.append(['Montaje', 0, '=B2+10'])
    path = tmp_path / 'relative.xlsx'
    book.save(path)
    rows = await ExcelFileParser().parse_schedule(path, include_evidence=True)
    assert rows[0]['start_date'] == 0
    assert rows[0]['end_date'] == 10

@pytest.mark.asyncio
async def test_header_currency_default_overridden_by_explicit_marker(tmp_path):
    book = Workbook()
    book.active.append(['Concepto', 'Importe (EUR)'])
    book.active.append(['Cable', 50])
    book.active.append(['Panel', 'USD 70'])
    path = tmp_path / 'currency.xlsx'
    book.save(path)
    rows = await ExcelFileParser().parse_budget(path, include_evidence=True)
    assert [row['currency'] for row in rows] == ['EUR', 'USD']
    assert rows.coverage['warnings'] == ['mixed_budget_currencies']

@pytest.mark.parametrize('formula', ['=TODAY()', "='[external.xlsx]Sheet'!A1", '=D2+1', '=1/0'])
@pytest.mark.asyncio
async def test_formula_unverified_in_both_modes(tmp_path, formula):
    book = Workbook()
    book.active.append(['Item', 'Quantity', 'Unit Price', 'Total'])
    book.active.append(['Cable', 2, 60, formula])
    path = tmp_path / 'unsupported.xlsx'
    book.save(path)
    rows = await ExcelFileParser().parse_budget(path)
    assert rows[0]['total'] is None
    assert rows.coverage['unverified_formula_cells'] == ['Sheet!D2']
    with pytest.raises(ExcelParsingError, match='formula'):
        await ExcelFileParser().parse_budget(path, include_evidence=True)
