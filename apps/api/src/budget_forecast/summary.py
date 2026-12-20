"""Compare two explicitly selected, complete budget snapshots without FX."""

from collections import defaultdict
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, localcontext
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

BudgetRole = Literal["contracted", "forecast"]
BudgetFormat = Literal["xlsx", "bc3"]
ComparisonReason = Literal[
    "missing_contracted", "missing_forecast", "mixed_currencies", "currency_mismatch"
]


class BudgetSourceSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_id: UUID
    revision_id: UUID


class BudgetSourceRef(BudgetSourceSelection):
    file: str
    format: BudgetFormat


class BudgetLineEvidence(BudgetSourceRef):
    sheet: str | None
    cell: str | None
    locator: str


class BudgetMoney(BaseModel):
    amount: Decimal
    currency: str


class BudgetSourceTotal(BaseModel):
    source: BudgetSourceRef
    total: BudgetMoney | None = Field(
        description="Null when the source contains multiple currencies."
    )
    totals_by_currency: list[BudgetMoney]
    line_count: int


class BudgetDeviation(BaseModel):
    amount: Decimal
    currency: str
    percentage: Decimal | None = Field(description="Null when the contracted amount is zero.")


class BudgetComparedItem(BaseModel):
    item_code: str
    description: str | None
    contracted: BudgetMoney | None
    forecast: BudgetMoney | None
    deviation: BudgetDeviation
    contracted_evidence: BudgetLineEvidence | None
    forecast_evidence: BudgetLineEvidence | None


class BudgetForecastSummary(BaseModel):
    project_id: UUID
    status: Literal["comparable", "not_comparable", "incomplete"]
    reason: ComparisonReason | None
    contracted: BudgetSourceTotal | None
    forecast: BudgetSourceTotal | None
    deviation: BudgetDeviation | None
    top_deviations: list[BudgetComparedItem] = Field(max_length=10)


@dataclass(frozen=True, slots=True)
class SourceLine:
    item_code: str
    description: str | None
    amount: Decimal
    currency: str
    sheet: str | None
    cell: str | None
    locator: str


@dataclass(frozen=True, slots=True)
class BudgetSnapshot:
    source: BudgetSourceRef
    lines: list[SourceLine]

    def total(self) -> BudgetSourceTotal:
        amounts: dict[str, Decimal] = defaultdict(Decimal)
        for line in self.lines:
            amounts[line.currency] += line.amount
        totals = [
            BudgetMoney(currency=currency, amount=amount)
            for currency, amount in sorted(amounts.items())
        ]
        return BudgetSourceTotal(
            source=self.source,
            total=totals[0] if len(totals) == 1 else None,
            totals_by_currency=totals,
            line_count=len(self.lines),
        )


def _deviation(contracted: Decimal, forecast: Decimal, currency: str) -> BudgetDeviation:
    difference = forecast - contracted
    return BudgetDeviation(
        amount=difference,
        currency=currency,
        percentage=(difference / contracted * 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if contracted
        else None,
    )


def _money(line: SourceLine | None) -> BudgetMoney | None:
    return BudgetMoney(amount=line.amount, currency=line.currency) if line else None


def _evidence(snapshot: BudgetSnapshot, line: SourceLine | None) -> BudgetLineEvidence | None:
    if line is None:
        return None
    return BudgetLineEvidence(
        **snapshot.source.model_dump(),
        sheet=line.sheet,
        cell=line.cell,
        locator=line.locator,
    )


def _item(
    code: str,
    contracted: BudgetSnapshot,
    forecast: BudgetSnapshot,
    before: SourceLine | None,
    after: SourceLine | None,
    currency: str,
) -> BudgetComparedItem:
    return BudgetComparedItem(
        item_code=code,
        description=(after.description if after else None)
        or (before.description if before else None),
        contracted=_money(before),
        forecast=_money(after),
        deviation=_deviation(
            before.amount if before else Decimal(0), after.amount if after else Decimal(0), currency
        ),
        contracted_evidence=_evidence(contracted, before),
        forecast_evidence=_evidence(forecast, after),
    )


def summarize(
    project_id: UUID,
    contracted: BudgetSnapshot | None,
    forecast: BudgetSnapshot | None,
) -> BudgetForecastSummary:
    # Sums over at most 10,000 numeric(24,6) lines and percentages remain exact
    # up to the documented percentage rounding, even with a 0.000001 baseline.
    with localcontext() as ctx:
        ctx.prec = 48
        before = contracted.total() if contracted else None
        after = forecast.total() if forecast else None
        summary = BudgetForecastSummary(
            project_id=project_id,
            status="incomplete",
            reason=None,
            contracted=before,
            forecast=after,
            deviation=None,
            top_deviations=[],
        )
        if before is None or after is None or contracted is None or forecast is None:
            summary.reason = "missing_contracted" if before is None else "missing_forecast"
            return summary
        if before.total is None or after.total is None:
            summary.status = "not_comparable"
            summary.reason = "mixed_currencies"
            return summary
        if before.total.currency != after.total.currency:
            summary.status = "not_comparable"
            summary.reason = "currency_mismatch"
            return summary

        currency = before.total.currency
        before_lines = {line.item_code: line for line in contracted.lines}
        after_lines = {line.item_code: line for line in forecast.lines}

        # Rank by magnitude, not percentage; do not rank unchanged lines.
        def ranking(code: str) -> tuple[Decimal, str]:
            b = before_lines.get(code)
            a = after_lines.get(code)
            difference = (a.amount if a else Decimal(0)) - (b.amount if b else Decimal(0))
            return (-abs(difference), code)

        codes = sorted(before_lines.keys() | after_lines.keys(), key=ranking)[:10]
        summary.status = "comparable"
        summary.deviation = _deviation(before.total.amount, after.total.amount, currency)
        summary.top_deviations = [
            _item(
                code, contracted, forecast, before_lines.get(code), after_lines.get(code), currency
            )
            for code in codes
            if ranking(code)[0] != 0
        ]
        return summary
