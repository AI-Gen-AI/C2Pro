from decimal import Decimal
from io import BytesIO
from uuid import uuid4

import pytest
from openpyxl import Workbook

from src.budget_forecast.source import BudgetSourceError, extract_xlsx_budget, parse_bc3_budget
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
    assert result["contracted"]["is_partial"] is False
    assert result["forecast"]["is_partial"] is False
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
        (False, False, "missing_both_sources"),
        (False, True, "missing_contracted"),
        (True, False, "missing_forecast"),
    ],
)
def test_missing_input_never_looks_like_zero(has_contracted, has_forecast, reason) -> None:
    source = snapshot("one.xlsx", [("01", "25", "EUR")])
    result = summarize(
        uuid4(), source if has_contracted else None, source if has_forecast else None
    )
    assert result.status == "not_comparable" and result.reason == reason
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
    extracted = extract_xlsx_budget(original)
    assert [(x.sheet, x.reason) for x in extracted.exclusions] == [
        ("Resumen", "unrecognized_sheet")
    ]
    assert [(r.item_code, r.amount, r.currency, r.sheet, r.cell) for r in extracted.lines] == [
        ("001", Decimal("1234.50"), "EUR", "Mediciones", "C4"),
        ("A02", Decimal(0), "EUR", "Extra", "C2"),
    ]


def test_boq_wbs_code_is_a_fallback_with_an_exact_extended_amount_locator() -> None:
    sheet = [
        ["Bill of Quantities"],
        ["WBS code", "Description", "Qty", "Unit", "Unit price (EUR)", "Total (EUR)"],
        ["01.1", "Hormigón", 2, "m3", 60, 120],
        ["01.2", "Acabados", 1, "ud", 5, 5],
        [None, "GRAND TOTAL", None, None, None, 999_999],
    ]
    extracted = extract_xlsx_budget(xlsx([("BoQ", sheet)]))
    assert extracted.exclusions == []
    assert [
        (line.item_code, line.amount, line.currency, line.locator) for line in extracted.lines
    ] == [
        ("01.1", Decimal(120), "EUR", "BoQ!F3"),
        ("01.2", Decimal(5), "EUR", "BoQ!F4"),
    ]


@pytest.mark.parametrize("preferred", ["Código de partida", "Partida", "Item"])
def test_existing_item_column_takes_precedence_over_wbs_without_row_fallback(preferred) -> None:
    result = extract_xlsx_budget(
        xlsx(
            [
                (
                    "BoQ",
                    [
                        ["WBS code", preferred, "Total (EUR)"],
                        ["8.1", "P.2", 20],
                        ["8.2", None, 10],
                    ],
                )
            ]
        )
    )
    assert [line.item_code for line in result.lines] == ["P.2"]
    assert [(entry.locator, entry.reason) for entry in result.exclusions] == [
        ("BoQ!C3", "missing_or_invalid_item_code"),
    ]


@pytest.mark.parametrize(
    ("rows", "expected"),
    [
        ([["WBS code", "Unit price (EUR)"], ["1.1", 20]], "unrecognized_sheet"),
        ([["WBS code", "Total"], ["1.1", 20]], "missing_currency_header"),
        ([["WBS code", "WBS Code", "Total (EUR)"], ["1.1", "2.1", 20]], "ambiguous_budget_headers"),
        ([["WBS code", "Total (EUR)"], ["1.1", "=2*10"]], "unverified_xlsx_cell"),
        ([["WBS code", "Total (EUR)"], ["1.1", 20], ["1.1", 10]], "duplicate_item_code"),
        ([["WBS code", "Description", "Total (EUR)"], [None, "Grand Total", 20]], "empty_sheet"),
    ],
)
def test_boq_wbs_fallback_does_not_relax_existing_validation(rows, expected) -> None:
    result = extract_xlsx_budget(xlsx([("BoQ", rows)]))
    assert result.lines == []
    assert result.exclusions and {entry.reason for entry in result.exclusions} == {expected}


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
    result = extract_xlsx_budget(xlsx([("Costes", rows)]))
    assert result.lines == []
    assert result.exclusions and all(item.reason == expected for item in result.exclusions)
    assert all(item.reason_text and item.sheet == "Costes" for item in result.exclusions)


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


def test_partial_workbook_lists_each_exclusion_without_claiming_a_total_or_ranking() -> None:
    result = extract_xlsx_budget(
        xlsx(
            [
                (
                    "Partidas",
                    [["Partida", "Importe (EUR)"], ["A.01", 50], ["A.02", "=5+5"], ["A.03", 22]],
                ),
                ("No reconocida", [["Producto", "Valor"], ["Operación", 18]]),
                ("Duplicadas", [["Partida", "Importe (EUR)"], ["A.03", 12]]),
            ]
        )
    )
    before = snapshot("completo.xlsx", [("A.01", "55", "EUR")])
    after = BudgetSnapshot(before.source, result.lines, result.exclusions)
    comparison = summarize(uuid4(), before, after)
    assert comparison.status == "partial" and comparison.reason == "excluded_rows_or_sheets"
    assert comparison.reason_text and "versión completa" in comparison.reason_text
    assert comparison.deviation is None and comparison.top_deviations == []
    assert comparison.contracted is not None and not comparison.contracted.is_partial
    assert comparison.forecast is not None and comparison.forecast.is_partial
    assert comparison.forecast.total is None
    assert comparison.forecast.totals_by_currency[0].amount == 50
    assert [
        (item.scope, item.locator, item.item_code, item.reason) for item in result.exclusions
    ] == [
        ("row", "Partidas!B3", "A.02", "unverified_xlsx_cell"),
        ("sheet", "No reconocida", None, "unrecognized_sheet"),
        ("row", "Partidas!B4", "A.03", "duplicate_item_code"),
        ("row", "Duplicadas!B2", "A.03", "duplicate_item_code"),
    ]


def test_amount_before_recognized_header_is_reported_in_exact_cell() -> None:
    result = extract_xlsx_budget(
        xlsx(
            [
                (
                    "Partidas",
                    [
                        ["Presupuesto de ejemplo"],
                        ["A.01", "150,50 EUR"],
                        ["Total general", "=SUM(B2:B2)"],
                        ["Partida", "Importe (EUR)"],
                        ["A.02", 75],
                    ],
                )
            ]
        )
    )
    assert [line.item_code for line in result.lines] == ["A.02"]
    assert [(item.locator, item.item_code, item.reason) for item in result.exclusions] == [
        ("Partidas!B2", "A.01", "unmapped_budget_row"),
    ]


@pytest.mark.parametrize("side", ["contracted", "forecast", "both"])
def test_no_usable_source_total_is_not_comparable_and_explains_the_next_step(side: str) -> None:
    full = snapshot("completo.xlsx", [("A.01", "50", "EUR")])
    inspection = extract_xlsx_budget(xlsx([("Partidas", [["Partida", "Importe"]])]))
    unassessed = BudgetSnapshot(full.source, inspection.lines, inspection.exclusions)
    result = summarize(
        uuid4(),
        unassessed if side in ("contracted", "both") else full,
        unassessed if side in ("forecast", "both") else full,
    )
    assert result.status == "not_comparable" and result.deviation is None
    assert result.reason == ("no_source_totals" if side == "both" else f"no_{side}_total")
    assert result.reason_text and "exclusiones" in result.reason_text
    assert result.contracted is not None and result.contracted.is_partial == (side != "forecast")
    assert result.forecast is not None and result.forecast.is_partial == (side != "contracted")


@pytest.mark.parametrize(
    ("other_currencies", "reason"),
    [
        (None, "missing_contracted"),
        ([], "no_contracted_total"),
        (["USD"], "currency_mismatch"),
        (["EUR", "USD"], "mixed_currencies"),
    ],
)
def test_forecast_exclusions_remain_partial_when_comparison_is_impossible(
    other_currencies, reason
) -> None:
    inspection = extract_xlsx_budget(
        xlsx([("Obra", [["Partida", "Importe (EUR)"], ["A.01", 50], ["A.02", "=5+5"]])])
    )
    partial = BudgetSnapshot(
        snapshot("incompleto.xlsx", []).source, inspection.lines, inspection.exclusions
    )
    other = (
        None
        if other_currencies is None
        else snapshot(
            "contrato.xlsx",
            [(str(i), "60", currency) for i, currency in enumerate(other_currencies)],
        )
    )
    result = summarize(uuid4(), other, partial).model_dump(mode="json")
    assert (result["status"], result["reason"]) == ("not_comparable", reason)
    assert result["deviation"] is None and result["top_deviations"] == []
    assert result["forecast"]["is_partial"] is True
    assert result["forecast"]["total"] is None
    assert result["forecast"]["exclusions"][0]["locator"] == "Obra!B3"
    if other is not None:
        assert result["contracted"]["is_partial"] is False
