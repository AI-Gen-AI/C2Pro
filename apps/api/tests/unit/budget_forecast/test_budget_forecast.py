from decimal import Decimal
from io import BytesIO
from uuid import uuid4

import pytest
from openpyxl import Workbook

from src.budget_forecast.source import BudgetSourceError, parse_bc3_budget, parse_xlsx_budget
from src.budget_forecast.summary import BudgetSnapshot, BudgetSourceRef, SourceLine, summarize


def snapshot(name: str, rows: list[tuple[str, str, str]]) -> BudgetSnapshot:
    return BudgetSnapshot(
        source=BudgetSourceRef(document_id=uuid4(), revision_id=uuid4(), file=name, format="xlsx"),
        lines=[
            SourceLine(code, None, Decimal(amount), currency, "Obra", f"C{i}", f"Obra!C{i}")
            for i, (code, amount, currency) in enumerate(rows, start=2)
        ],
    )


def xlsx(sheets: list[tuple[str, list[list[object]]]]) -> bytes:
    book = Workbook()
    book.remove(book.active)
    for name, rows in sheets:
        sheet = book.create_sheet(name)
        for row in rows:
            sheet.append(row)
    data = BytesIO()
    book.save(data)
    book.close()
    return data.getvalue()


def test_variances_compare_full_versions_and_keep_original_evidence() -> None:
    before = snapshot(
        "contrato.xlsx", [("01", "10.13", "EUR"), ("02", "0.00", "EUR"), ("03", "80", "EUR")]
    )
    after = snapshot(
        "prevision.xlsx", [("01", "7.73", "EUR"), ("02", "5", "EUR"), ("04", "75", "EUR")]
    )
    result = summarize(uuid4(), before, after).model_dump(mode="json")
    assert result["status"] == "comparable"
    assert result["deviation"] == {"amount": "-2.40", "currency": "EUR", "percentage": "-2.66"}
    assert [row["item_code"] for row in result["top_deviations"]] == ["03", "04", "02", "01"]
    removed, new, zero, matched = result["top_deviations"]
    assert removed["forecast"] is None and removed["forecast_evidence"] is None
    assert removed["deviation"]["percentage"] == "-100.00"
    assert new["contracted"] is None and new["deviation"]["percentage"] is None
    assert zero["contracted"]["amount"] == "0.00" and zero["deviation"]["percentage"] is None
    assert matched["contracted_evidence"]["file"] == "contrato.xlsx"
    assert matched["forecast_evidence"]["cell"] == "C2"


def test_eur_and_usd_are_never_ranked_or_subtracted() -> None:
    before = snapshot("contrato.xlsx", [("01", "100", "EUR")])
    after = snapshot("prevision.xlsx", [("01", "150", "USD")])
    result = summarize(uuid4(), before, after).model_dump(mode="json")
    assert (result["status"], result["reason"]) == ("not_comparable", "currency_mismatch")
    assert result["contracted"]["total"] == {"amount": "100", "currency": "EUR"}
    assert result["forecast"]["total"] == {"amount": "150", "currency": "USD"}
    assert result["deviation"] is None
    assert result["top_deviations"] == []


def test_mixed_currency_keeps_only_per_denomination_totals() -> None:
    before = snapshot("contrato.xlsx", [("01", "100", "EUR"), ("02", "50", "USD")])
    result = summarize(uuid4(), before, before).model_dump(mode="json")
    assert result["status"] == "not_comparable" and result["reason"] == "mixed_currencies"
    assert result["forecast"]["total"] is None and result["deviation"] is None
    assert result["forecast"]["totals_by_currency"] == [
        {"amount": "100", "currency": "EUR"},
        {"amount": "50", "currency": "USD"},
    ]


def test_rank_limits_to_ten_and_breaks_magnitude_ties_by_code() -> None:
    before = snapshot("before.xlsx", [(f"{i:02}", "0", "EUR") for i in range(12)])
    after = snapshot("after.xlsx", [(f"{i:02}", str((-1) ** i * 5), "EUR") for i in range(12)])
    result = summarize(uuid4(), before, after)
    assert [row.item_code for row in result.top_deviations] == [f"{i:02}" for i in range(10)]
    assert result.deviation is not None and result.deviation.percentage is None


@pytest.mark.parametrize(
    "has_contracted,has_forecast,reason",
    [
        (False, False, "missing_contracted"),
        (False, True, "missing_contracted"),
        (True, False, "missing_forecast"),
    ],
)
def test_missing_input_never_looks_like_zero(has_contracted, has_forecast, reason) -> None:
    source = snapshot("one.xlsx", [("01", "25", "EUR")])
    result = summarize(
        uuid4(), source if has_contracted else None, source if has_forecast else None
    )
    assert result.status == "incomplete" and result.reason == reason
    assert result.deviation is None and not result.top_deviations


def test_xlsx_multiple_sheets_and_exact_amount_cell_addresses() -> None:
    original = xlsx(
        [
            ("Resumen", [["Presupuesto"]]),
            (
                "Mediciones",
                [
                    ["Obra"],
                    ["Código", "Partida", "Importe (EUR)", "Medición"],
                    ["01#", "Capítulo", 70, None],
                    ["001", "Hormigón", "1.234,50", 2],
                    ["Total general", None, "=SUM(C3:C4)", None],
                ],
            ),
            ("Extra", [["Item code", "Currency", "Coste previsto"], ["A02", "EUR", 0]]),
        ]
    )
    extracted = parse_xlsx_budget(original)
    assert [(r.item_code, r.amount, r.currency, r.sheet, r.cell) for r in extracted] == [
        ("001", Decimal("1234.50"), "EUR", "Mediciones", "C4"),
        ("A02", Decimal(0), "EUR", "Extra", "C2"),
    ]


@pytest.mark.parametrize(
    ("rows", "expected"),
    [
        ([["Partida", "Importe"], ["001", 1]], "missing_currency_header"),
        ([["Partida", "Importe", "Moneda"], ["001", "=2+1", "EUR"]], "unverified_xlsx_cell"),
        (
            [["Partida", "Importe", "Moneda"], ["001", "EUR 10", "USD"]],
            "xlsx_currency_conflicts_with_amount",
        ),
        (
            [["Partida", "Importe", "Total", "Moneda"], ["001", 1, 1, "EUR"]],
            "ambiguous_budget_headers",
        ),
        (
            [["Partida", "Importe (EUR)", "Moneda"], ["001", 10, "USD"]],
            "xlsx_currency_conflicts_with_header",
        ),
        (
            [["Partida", "Importe (EUR)"], ["001", "10.000"]],
            "invalid_or_excessively_precise_amount",
        ),
        (
            [["Partida", "Importe (EUR)"], ["001", 0.0000001]],
            "invalid_or_excessively_precise_amount",
        ),
        ([["Partida", "Importe (EUR)"], ["01", 10], ["01", 20]], "duplicate_item_code"),
        ([["Partida", "Importe (EUR)"], [None, 10]], "missing_or_invalid_item_code"),
    ],
)
def test_xlsx_rejects_guessing_or_partial_results(rows, expected) -> None:
    with pytest.raises(BudgetSourceError, match=expected):
        parse_xlsx_budget(xlsx([("Costes", rows)]))


def test_preparsed_bc3_preserves_real_partida_reference_not_spreadsheet_coordinates() -> None:
    imported = parse_bc3_budget(
        {
            "header": {"currency": "EUR"},
            "chapters": [
                {
                    "code": "01#",
                    "total": 40,
                    "units": [
                        {"code": "01.001", "description": "Muro", "total": "40.01", "price": "2"},
                    ],
                }
            ],
        }
    )
    assert imported == [
        SourceLine("01.001", "Muro", Decimal("40.01"), "EUR", None, None, "BC3:partida:01.001")
    ]


def test_preparsed_bc3_rejects_a_unit_price_instead_of_total() -> None:
    with pytest.raises(BudgetSourceError, match="invalid_or_excessively_precise_amount"):
        parse_bc3_budget(
            {"currency": "EUR", "chapters": [{"units": [{"code": "01", "price": 100}]}]}
        )
