"""Compare two explicitly selected, complete budget snapshots without FX."""

from collections import defaultdict
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal, localcontext
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, WithJsonSchema

# Los dos lados de la comparación del presupuesto. No crece: la comparación es
# contratado contra previsión actualizada y sigue igual.
BudgetRole = Literal["contracted", "forecast"]
# PROVISIONAL (decisión de producto pendiente): el rol que la ruta de selección acepta.
# `cost_baseline` es el presupuesto de coste aprobado del plan de compras; se guarda con
# su documento y su revisor, y queda **fuera** del resumen contratado/previsión, que no
# cambia. Se lee donde se usa: el plan de compras.
BudgetSelectionRole = Literal["contracted", "forecast", "cost_baseline"]
BudgetFormat = Literal["xlsx", "bc3"]
ComparisonReason = Literal[
    "missing_contracted",
    "missing_forecast",
    "missing_both_sources",
    "no_contracted_total",
    "no_forecast_total",
    "no_source_totals",
    "mixed_currencies",
    "currency_mismatch",
    "excluded_rows_or_sheets",
]

_REASON_TEXT: dict[ComparisonReason, str] = {
    "missing_contracted": "Falta seleccionar el presupuesto contratado.",
    "missing_forecast": "Falta seleccionar la previsión actualizada.",
    "missing_both_sources": "Selecciona el presupuesto contratado y la previsión actualizada para compararlos.",
    "no_contracted_total": "No se pudo calcular el total contratado. Corrige el archivo según las exclusiones y selecciona una nueva revisión.",
    "no_forecast_total": "No se pudo calcular el total de previsión. Corrige el archivo según las exclusiones y selecciona una nueva revisión.",
    "no_source_totals": "Ninguna fuente tiene un total utilizable. Corrige las exclusiones y selecciona nuevas revisiones.",
    "mixed_currencies": "Al menos una fuente contiene varias monedas. Elige versiones con una misma moneda para compararlas.",
    "currency_mismatch": "El contratado y la previsión usan monedas distintas. Selecciona fuentes con la misma moneda.",
    "excluded_rows_or_sheets": "Se excluyeron hojas o partidas. Revisa las exclusiones y selecciona una versión completa para calcular la desviación.",
}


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


# Keep the published decimal-string schema independent of the Pydantic default.
# This only controls the response schema; arithmetic and serialization stay Decimal.
_BudgetDecimal = Annotated[
    Decimal,
    WithJsonSchema(
        {"type": "string", "pattern": r"^(?!^[-+.]*$)[+-]?0*\d*\.?\d*$"}, mode="serialization"
    ),
]


class BudgetMoney(BaseModel):
    amount: _BudgetDecimal
    currency: str


class BudgetSourceExclusion(BaseModel):
    scope: Literal["sheet", "row"]
    sheet: str
    locator: str
    item_code: str | None
    reason: str
    reason_text: str


class BudgetSourceTotal(BaseModel):
    source: BudgetSourceRef
    total: BudgetMoney | None = Field(
        description="Null when the source is partial, has no usable amounts or contains multiple currencies."
    )
    totals_by_currency: list[BudgetMoney]
    line_count: int
    is_partial: bool = Field(
        description="True when rows or sheets are excluded, independent of comparison status."
    )
    exclusions: list[BudgetSourceExclusion]


class BudgetDeviation(BaseModel):
    amount: _BudgetDecimal
    currency: str
    percentage: _BudgetDecimal | None = Field(
        description="Null when the contracted amount is zero."
    )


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
    status: Literal["comparable", "not_comparable", "partial"]
    reason: ComparisonReason | None
    reason_text: str | None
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
    exclusions: list[BudgetSourceExclusion] = field(default_factory=list)

    def total(self) -> BudgetSourceTotal:
        amounts: dict[str, Decimal] = defaultdict(Decimal)
        for line in self.lines:
            amounts[line.currency] += line.amount
        totals = [
            BudgetMoney(currency=currency, amount=amount)
            for currency, amount in sorted(amounts.items())
        ]
        is_partial = bool(self.exclusions)
        return BudgetSourceTotal(
            source=self.source,
            total=totals[0] if len(totals) == 1 and not is_partial else None,
            totals_by_currency=totals,
            line_count=len(self.lines),
            is_partial=is_partial,
            exclusions=self.exclusions,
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


def _with_reason(summary: BudgetForecastSummary, reason: ComparisonReason) -> BudgetForecastSummary:
    summary.reason = reason
    summary.reason_text = _REASON_TEXT[reason]
    return summary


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
            status="not_comparable",
            reason=None,
            reason_text=None,
            contracted=before,
            forecast=after,
            deviation=None,
            top_deviations=[],
        )
        if before is None or after is None or contracted is None or forecast is None:
            return _with_reason(
                summary,
                "missing_both_sources"
                if before is None and after is None
                else ("missing_contracted" if before is None else "missing_forecast"),
            )
        if not before.totals_by_currency and not after.totals_by_currency:
            return _with_reason(summary, "no_source_totals")
        if not before.totals_by_currency:
            return _with_reason(summary, "no_contracted_total")
        if not after.totals_by_currency:
            return _with_reason(summary, "no_forecast_total")
        if len(before.totals_by_currency) > 1 or len(after.totals_by_currency) > 1:
            return _with_reason(summary, "mixed_currencies")
        currency = before.totals_by_currency[0].currency
        if currency != after.totals_by_currency[0].currency:
            return _with_reason(summary, "currency_mismatch")
        if before.is_partial or after.is_partial:
            summary.status = "partial"
            return _with_reason(summary, "excluded_rows_or_sheets")

        assert before.total is not None and after.total is not None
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
