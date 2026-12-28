"""C2 (2b): the three amounts and the approved cost roll-up never mix."""

from decimal import Decimal

import pytest

from src.procurement.domain.package_cost_summary import (
    CostLine,
    CostLineError,
    PackageCosts,
    combine,
    contracted_amount,
    from_budget_rows,
    item_forecast,
    rollup_by_node,
    summarise_by_node,
    summarise_package,
    unbudgeted_cost,
)

D = Decimal


def _line(code: str, amount: str, parent: str | None = None) -> CostLine:
    return CostLine(code, D(amount), parent)


def test_children_add_up_to_the_part_and_an_own_line_is_added_too():
    lines = [_line("3.2", "100.00"), _line("3.2.1", "40.50", "3.2"), _line("3.2.2", "9.50", "3.2")]
    assert item_forecast("3.2", lines) == D("150.00")
    assert item_forecast("3.2.1", lines) == D("40.50")
    assert item_forecast("3.3", lines) is None


def test_a_part_without_its_own_line_still_gets_the_sum_of_its_children():
    lines = [_line("3.2.1", "40.50", "3.2"), _line("3.2.2", "9.50", "3.2")]
    assert item_forecast("3.2", lines) == D("50.00")


def test_cost_hanging_from_no_contracted_part_is_unbudgeted_and_never_takes_a_margin():
    lines = [
        _line("3.2.1", "40.00", "3.2"),
        _line("9.9", "15.00"),
        _line("9.9.1", "5.00", "9.9"),
    ]
    assert unbudgeted_cost(["3.2"], lines) == D("20.00")
    assert unbudgeted_cost(["3.2", "9.9"], lines) is None
    assert unbudgeted_cost(["3.2", "9.9", "9.9.1"], lines) is None


def test_three_amounts_keep_their_own_origin_and_compare_against_the_right_side():
    lines = [_line("3.2.1", "800.00", "3.2"), _line("3.2.2", "100.00", "3.2")]
    costs = summarise_package(
        contracted=D("1000.00"),
        purchased=D("950.00"),
        contracted_codes=["3.2"],
        cost_lines=lines,
    )
    assert costs.contracted == D("1000.00")
    assert costs.forecast == D("900.00")
    assert costs.purchased == D("950.00")
    assert costs.variance_vs_forecast == D("50.00")
    assert costs.margin_vs_contracted == D("50.00")
    assert costs.unbudgeted_cost is None


def test_missing_data_stays_without_data_and_never_becomes_a_silent_zero():
    costs = summarise_package(contracted=D("1000.00"), purchased=None, cost_lines=())
    assert costs.forecast is None
    assert costs.variance_vs_forecast is None
    assert costs.margin_vs_contracted is None
    assert summarise_package(contracted=None, purchased=D("10.00")) == PackageCosts(purchased=D("10.00"))


def test_contracted_amount_is_the_sum_of_the_parts_and_none_when_there_are_none():
    assert contracted_amount([_line("3.2", "10.00"), _line("3.3", "5.00")]) == D("15.00")
    assert contracted_amount([]) is None


def test_codes_and_amounts_are_validated():
    with pytest.raises(CostLineError):
        CostLine(" 3.2", D("1"))
    with pytest.raises(CostLineError):
        CostLine("3.2", D("-1"))
    with pytest.raises(CostLineError):
        CostLine("3.2", 1.0)  # type: ignore[arg-type]
    with pytest.raises(CostLineError):
        CostLine("3.2", D("1"), "3.2")


def test_a_cycle_is_refused_instead_of_counting_forever():
    lines = [_line("3.2", "1", "3.2.1"), _line("3.2.1", "1", "3.2")]
    with pytest.raises(CostLineError):
        item_forecast("3.2", lines)
    with pytest.raises(CostLineError):
        unbudgeted_cost([], lines)


def test_wbs_node_rolls_up_its_packages_and_keeps_without_data_where_nothing_is_known():
    one = summarise_package(contracted=D("100"), purchased=D("80"), cost_lines=[_line("3.2", "70")])
    two = summarise_package(contracted=D("50"), purchased=None, cost_lines=())
    node = combine([one, two])
    assert node.contracted == D("150")
    assert node.forecast == D("70")
    assert node.purchased == D("80")
    assert node.variance_vs_forecast is None
    assert node.margin_vs_contracted is None
    assert combine([PackageCosts(), PackageCosts()]) == PackageCosts()
    assert summarise_by_node({"N1": [one], "N2": [two]})["N1"].contracted == D("100")


def test_rows_from_the_package_read_the_three_amounts_without_mixing_them():
    rows = [
        ("contracted", "3.2", D("1000.00"), None, "EUR"),
        ("cost_baseline", "3.2.1", D("400.00"), "3.2", "EUR"),
        ("cost_baseline", "3.2.2", D("150.00"), "3.2", "EUR"),
        ("cost_baseline", "9.9", D("50.00"), None, "EUR"),
    ]
    costs = from_budget_rows(purchased=D("1200.00"), rows=rows, currency="EUR")
    assert costs.contracted == D("1000.00")
    assert costs.forecast == D("600.00")
    assert costs.purchased == D("1200.00")
    assert costs.unbudgeted_cost == D("50.00")
    assert costs.variance_vs_forecast == D("600.00")
    assert costs.margin_vs_contracted == D("-200.00")
    assert from_budget_rows(purchased=None, rows=[], currency="EUR") == PackageCosts()


def test_lines_in_another_currency_leave_the_amounts_without_data():
    rows = [
        ("contracted", "3.2", D("1000.00"), None, "USD"),
        ("cost_baseline", "3.2.1", D("400.00"), "3.2", "USD"),
    ]
    costs = from_budget_rows(purchased=D("900.00"), rows=rows, currency="EUR")
    assert costs == PackageCosts(purchased=D("900.00"))
    assert costs.contracted is None and costs.forecast is None
    assert costs.variance_vs_forecast is None and costs.margin_vs_contracted is None


def test_two_currencies_inside_one_role_never_add_up():
    rows = [
        ("contracted", "3.2", D("1000.00"), None, "EUR"),
        ("contracted", "3.3", D("500.00"), None, "USD"),
    ]
    costs = from_budget_rows(purchased=None, rows=rows, currency="EUR")
    assert costs.contracted is None


def test_a_node_that_mixes_currencies_keeps_its_amounts_without_data():
    eur = summarise_package(contracted=D("100"), purchased=D("80"), cost_lines=[_line("3.2", "70")])
    usd = summarise_package(contracted=D("200"), purchased=D("150"), cost_lines=[_line("3.3", "120")])
    # El orden de los paquetes no cambia el resultado: no hay total honesto en ninguno de los dos.
    assert rollup_by_node({"N1": [("EUR", eur), ("USD", usd)]}) == {"N1": PackageCosts()}
    assert rollup_by_node({"N1": [("USD", usd), ("EUR", eur)]}) == {"N1": PackageCosts()}
    # Con una sola moneda sí suma, y una moneda desconocida no estorba.
    assert rollup_by_node({"N1": [("EUR", eur), ("EUR", usd)]})["N1"].contracted == D("300")
    assert rollup_by_node({"N1": [("EUR", eur), (None, usd)]})["N1"].contracted == D("300")
