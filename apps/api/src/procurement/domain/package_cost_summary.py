"""Three amounts per purchasing package and the approved cost roll-up.

The three amounts are never mixed:

- ``contracted``: what the project has contracted for the part (budget line with the
  existing ``contracted`` role).
- ``forecast``: the approved cost baseline (the new ``cost_baseline`` role), never the
  ``forecast`` role, which mixes the parser cost with the updated forecast.
- ``purchased``: what has actually been ordered or contracted for the package
  (``procurement_packages.amount``).

A cost line hangs from a contracted part through an explicit parent, never through an
``item_code`` prefix: with prefixes ``3.2.10`` would fall under ``3.2.1``.

Any amount that cannot be computed stays ``None``, which the plan shows as «sin dato».
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

CENTS = Decimal("0.01")

CONTRACTED = "contracted"
COST_BASELINE = "cost_baseline"

MAX_ITEM_CODE = 160


class CostLineError(ValueError):
    """The cost baseline cannot be read as a tree of parts."""


def _clean_code(value: str, field: str) -> str:
    if not isinstance(value, str):
        raise CostLineError(f"{field} must be text")
    code = value.strip()
    if not code or code != value or len(code) > MAX_ITEM_CODE:
        raise CostLineError(f"{field} must be a trimmed code of 1 to {MAX_ITEM_CODE} characters")
    return code


def to_cents(value: Decimal) -> Decimal:
    """El dinero sale siempre con dos decimales, aunque la base guarde seis."""

    return value.quantize(CENTS, rounding=ROUND_HALF_UP)


def _clean_amount(value: Decimal) -> Decimal:
    if not isinstance(value, Decimal):
        raise CostLineError("amounts require Decimal, never float")
    if not value.is_finite():
        raise CostLineError("amounts require a finite Decimal")
    # Un ajuste negativo es un importe legítimo del presupuesto: el importador y la tabla lo
    # admiten, y tiene que sumar como cualquier otro en vez de tumbar la lectura entera.
    return to_cents(value)


@dataclass(frozen=True, slots=True)
class CostLine:
    """One approved cost baseline line, optionally hanging from a contracted part."""

    item_code: str
    amount: Decimal
    parent_item_code: str | None = None

    def __post_init__(self) -> None:
        code = _clean_code(self.item_code, "item_code")
        # El importe se guarda ya en céntimos: así ninguna suma aguas abajo arrastra seis decimales.
        object.__setattr__(self, "amount", _clean_amount(self.amount))
        if self.parent_item_code is not None:
            parent = _clean_code(self.parent_item_code, "parent_item_code")
            if parent == code:
                raise CostLineError("a cost line cannot be its own parent")


@dataclass(frozen=True, slots=True)
class PackageCosts:
    """What the plan shows for one package or one WBS node; None means «sin dato»."""

    contracted: Decimal | None = None
    forecast: Decimal | None = None
    purchased: Decimal | None = None
    variance_vs_forecast: Decimal | None = None
    margin_vs_contracted: Decimal | None = None
    unbudgeted_cost: Decimal | None = None


def _children(lines: Iterable[CostLine]) -> dict[str, list[CostLine]]:
    children: dict[str, list[CostLine]] = {}
    for line in lines:
        if line.parent_item_code is not None:
            children.setdefault(line.parent_item_code, []).append(line)
    return children


def item_forecast(item_code: str, lines: Iterable[CostLine]) -> Decimal | None:
    """Forecast of one part: its own amount plus every descendant, or None if absent.

    A part with no line of its own still gets a forecast when its children have one, which
    is how ``3.2.1`` and ``3.2.2`` add up to ``3.2``.
    """

    code = _clean_code(item_code, "item_code")
    rows = list(lines)
    by_code = {line.item_code: line for line in rows}
    children = _children(rows)
    if code not in by_code and code not in children:
        return None
    total = Decimal(0)
    seen: set[str] = set()
    stack = [code]
    while stack:
        current = stack.pop()
        if current in seen:
            raise CostLineError(f"cost baseline cycle at {current}")
        seen.add(current)
        line = by_code.get(current)
        if line is not None:
            total += line.amount
        stack.extend(child.item_code for child in children.get(current, ()))
    return total


def contracted_amount(lines: Iterable[CostLine]) -> Decimal | None:
    """Contracted amount of the parts of one package; None when there are none."""

    rows = list(lines)
    if not rows:
        return None
    return sum((_clean_amount(line.amount) for line in rows), Decimal(0))


def unbudgeted_cost(
    contracted_codes: Iterable[str], lines: Iterable[CostLine]
) -> Decimal | None:
    """Cost that hangs from no contracted part; it carries no margin.

    A line belongs to a contracted part when some ancestor in its parent chain is one of
    ``contracted_codes``. Lines whose chain ends anywhere else are unbudgeted.
    """

    codes = {_clean_code(code, "contracted code") for code in contracted_codes}
    rows = list(lines)
    by_code = {line.item_code: line for line in rows}
    total = Decimal(0)
    found = False
    for line in rows:
        if line.item_code in codes:
            continue
        current: str | None = line.parent_item_code
        reached = False
        seen: set[str] = set()
        while current is not None:
            if current in seen:
                raise CostLineError(f"cost baseline cycle at {current}")
            seen.add(current)
            if current in codes:
                reached = True
                break
            parent = by_code.get(current)
            current = parent.parent_item_code if parent is not None else None
        if not reached:
            found = True
            total += line.amount
    if not found:
        return None
    return total


def summarise_package(
    *,
    contracted: Decimal | None,
    purchased: Decimal | None,
    contracted_codes: Iterable[str] = (),
    cost_lines: Iterable[CostLine] = (),
) -> PackageCosts:
    """Three amounts plus the two comparisons, with «sin dato» for what cannot be computed.

    ``variance_vs_forecast`` is purchased minus forecast: what was actually bought against
    the approved cost baseline. ``margin_vs_contracted`` is contracted minus purchased:
    what is left of the contracted part once the purchase is issued. Each one stays None
    when either side is missing, and never becomes a silent zero.
    """

    rows = list(cost_lines)
    forecast = sum((_clean_amount(line.amount) for line in rows), Decimal(0)) if rows else None
    unbudgeted = unbudgeted_cost(contracted_codes, rows) if rows else None
    variance = (
        purchased - forecast if purchased is not None and forecast is not None else None
    )
    margin = contracted - purchased if contracted is not None and purchased is not None else None
    return PackageCosts(
        contracted=contracted,
        forecast=forecast,
        purchased=purchased,
        variance_vs_forecast=variance,
        margin_vs_contracted=margin,
        unbudgeted_cost=unbudgeted,
    )


def combine(summaries: Iterable[PackageCosts]) -> PackageCosts:
    """WBS node roll-up.

    Amounts add up what is known, and stay None when nothing is known. The two comparisons
    are recomputed on the node totals and stay None unless every package behind them has
    both sides: a node with one package missing its purchased amount has no honest margin.
    """

    rows = list(summaries)

    def _total(values: list[Decimal | None]) -> Decimal | None:
        known = [value for value in values if value is not None]
        return sum(known, Decimal(0)) if known else None

    contracted = _total([row.contracted for row in rows])
    forecast = _total([row.forecast for row in rows])
    purchased = _total([row.purchased for row in rows])
    complete_forecast = bool(rows) and all(row.forecast is not None for row in rows)
    complete_purchased = bool(rows) and all(row.purchased is not None for row in rows)
    complete_contracted = bool(rows) and all(row.contracted is not None for row in rows)
    variance: Decimal | None = None
    if complete_forecast and complete_purchased and forecast is not None and purchased is not None:
        variance = purchased - forecast
    margin: Decimal | None = None
    if complete_contracted and complete_purchased and contracted is not None and purchased is not None:
        margin = contracted - purchased
    return PackageCosts(
        contracted=contracted,
        forecast=forecast,
        purchased=purchased,
        variance_vs_forecast=variance,
        margin_vs_contracted=margin,
        unbudgeted_cost=_total([row.unbudgeted_cost for row in rows]),
    )


def from_budget_rows(
    *,
    purchased: Decimal | None,
    rows: Iterable[tuple[str, str, Decimal, str | None, str | None]],
    currency: str | None = None,
) -> PackageCosts:
    """Read the three amounts straight from the package's budget rows.

    Each row is (role, item_code, amount, parent_item_code, line_currency). The contracted
    rows are the parts of the package; the cost_baseline rows are the approved cost, each
    hanging from one of those parts or from another cost line.

    Money is never added across currencies: when a role's lines do not share one currency,
    or that currency is not the package's, the amounts that depend on them stay «sin dato»
    instead of becoming a number with the wrong label.
    """

    if not currency:
        # Sin moneda del paquete no hay unidad acreditada: no se calcula ningún importe.
        return PackageCosts(purchased=None)

    contracted_rows: list[CostLine] = []
    cost_rows: list[CostLine] = []
    contracted_currencies: set[str | None] = set()
    cost_currencies: set[str | None] = set()
    for role, item_code, amount, parent_item_code, line_currency in rows:
        if role == CONTRACTED:
            contracted_rows.append(CostLine(item_code, amount))
            contracted_currencies.add(line_currency)
        elif role == COST_BASELINE:
            cost_rows.append(CostLine(item_code, amount, parent_item_code))
            cost_currencies.add(line_currency)
    if not _one_currency(contracted_currencies, currency) or not _one_currency(cost_currencies, currency):
        return PackageCosts(purchased=purchased)
    return summarise_package(
        contracted=contracted_amount(contracted_rows),
        purchased=purchased,
        contracted_codes=[line.item_code for line in contracted_rows],
        cost_lines=cost_rows,
    )


def _one_currency(currencies: set[str | None], package_currency: str | None) -> bool:
    """True only when every line states the same currency and it is the package's.

    A line with no currency leaves the set unaccredited: it is not assumed to be the
    package's. Without that, a line of unknown unit would be added to another one and the
    total would carry a currency nobody stated.
    """

    if any(not value for value in currencies):
        return False
    if len(currencies) > 1:
        return False
    return not (package_currency and currencies and package_currency not in currencies)


def rollup_by_node(
    node_packages: Mapping[str, Iterable[tuple[str | None, PackageCosts]]]
) -> dict[str, PackageCosts]:
    """Per WBS node: the roll-up of its packages, never across different currencies.

    A node whose packages do not share one currency has no honest total, so every amount
    stays «sin dato». The caller keeps the node visible and says why.
    """

    rolled: dict[str, PackageCosts] = {}
    for node, entries in node_packages.items():
        pairs = list(entries)
        currencies = {currency for currency, _ in pairs}
        # Una moneda ausente deja el nodo sin unidad acreditada: no hay total honesto.
        rolled[node] = (
            combine(costs for _, costs in pairs)
            if len(currencies) == 1 and None not in currencies
            else PackageCosts()
        )
    return rolled


def summarise_by_node(node_packages: Mapping[str, Iterable[PackageCosts]]) -> dict[str, PackageCosts]:
    """Per WBS node: the roll-up of its packages, aligned through the contracted part."""

    return {node: combine(rows) for node, rows in node_packages.items()}
