"""TS-UD-HEALTH-B10-005: disconnected projections for the Plazos and Budget contracts.

The future tenant-scoped readers will call these functions with structured data
and separately resolved authority. There is no production registration here.
A serialized response alone cannot approve a baseline or validate a forecast.
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError

from src.health.domain.b10 import (
    BaselineHistory,
    BudgetComparison,
    BudgetExclusion,
    BudgetLine,
    Currency,
    DatedEvidence,
    Milestone,
    MoneyEvidence,
    NonBlank,
    RevisionEvidence,
    ScheduleComparison,
    unique_ids,
)


class _Authority(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class SourceScope(_Authority):
    project_id: UUID
    tenant_id: UUID


class ApprovedMilestone(_Authority):
    """Exact contractual obligation and its baseline-bound dates, when known."""

    deadline_id: UUID
    contract_revision: RevisionEvidence
    forecast: DatedEvidence | None = None
    actual: DatedEvidence | None = None
    linked: bool = True


class ScheduleAuthority(_Authority):
    scope: SourceScope
    baseline: RevisionEvidence | None = None
    history: BaselineHistory | None = None
    completion_milestone_id: UUID | None = None
    forecast_update_due_at: AwareDatetime | None = None
    milestones: tuple[ApprovedMilestone, ...] = ()
    inventory_complete: bool = False


class BudgetAuthority(_Authority):
    scope: SourceScope
    # Record the published source revision, separately from how it was approved.
    contracted_source: RevisionEvidence | None = None
    forecast_source: RevisionEvidence | None = None
    history: BaselineHistory | None = None
    forecast_update_due_at: AwareDatetime | None = None
    contracted_approved: bool = False
    forecast_validated: bool = False
    scope_reconciled: bool = False
    tax_basis_matches: bool = False


class _WireSubset(BaseModel):
    # The fixture validation script checks the full upstream OpenAPI schema.
    # Each projection models only fields it trusts itself to interpret.
    model_config = ConfigDict(extra="ignore", allow_inf_nan=False)


class _DeadlineEvidence(_WireSubset):
    revision_id: UUID
    clause_id: UUID
    page: int = Field(gt=0)
    page_end: int = Field(gt=0)


class _Deadline(_WireSubset):
    id: UUID
    due_date: date | None
    evidence: _DeadlineEvidence


class _Deadlines(_WireSubset):
    items: tuple[_Deadline, ...]


def _pinned(
    source: RevisionEvidence | None, revision_id: UUID, cutoff: datetime
) -> RevisionEvidence | None:
    if source is None or source.revision_id != revision_id or source.observed_at > cutoff:
        return None
    return source


def _due(
    row: _Deadline | None, approval: RevisionEvidence, cutoff: datetime
) -> DatedEvidence | None:
    if (
        row is None
        or row.due_date is None
        or _pinned(approval, row.evidence.revision_id, cutoff) is None
        or row.evidence.page_end < row.evidence.page
    ):
        return None
    evidence = row.evidence
    pages = (
        f"{evidence.page}–{evidence.page_end}"
        if evidence.page != evidence.page_end
        else str(evidence.page)
    )
    return DatedEvidence(
        date=row.due_date,
        source=approval.model_copy(
            update={"locator": f"p. {pages}, cláusula {evidence.clause_id}"}
        ),
    )


def project_schedule_deadlines(
    payload: object,
    *,
    scope: SourceScope,
    authority: ScheduleAuthority | None,
    cutoff: datetime,
) -> ScheduleComparison | None:
    """Use approved contractual rows and separately validated dates, not alert status.

    Plazos has no project ID in its body. The authenticated tenant/project read
    is owned by the calling port; its authority must match exactly that scope.
    """
    if authority is not None and authority.scope != scope:
        return None
    try:
        observation = _Deadlines.model_validate(payload)
    except ValidationError:
        return None
    if authority is None:
        return ScheduleComparison() if observation.items else None
    ids = [str(item.id) for item in observation.items]
    approved = [str(item.deadline_id) for item in authority.milestones]
    if not unique_ids(ids) or not unique_ids(approved):
        return ScheduleComparison(approved_baseline=authority.baseline)
    rows = {row.id: row for row in observation.items}
    milestones = tuple(
        Milestone(
            id=str(item.deadline_id),
            due=_due(rows.get(item.deadline_id), item.contract_revision, cutoff),
            actual=item.actual,
            forecast=item.forecast,
            linked=item.linked,
        )
        for item in authority.milestones
    )
    return ScheduleComparison(
        approved_baseline=authority.baseline,
        completion_milestone_id=str(authority.completion_milestone_id)
        if authority.completion_milestone_id is not None
        else None,
        forecast_update_due_at=authority.forecast_update_due_at,
        history=authority.history,
        inventory_complete=authority.inventory_complete
        and all(item.due is not None for item in milestones),
        milestones=milestones,
    )


class _BudgetSource(_WireSubset):
    revision_id: UUID


class _BudgetLocation(_BudgetSource):
    locator: NonBlank


class _BudgetMoney(_WireSubset):
    amount: Decimal
    currency: Currency


class _BudgetExclusion(_WireSubset):
    scope: Literal["sheet", "row"]
    sheet: NonBlank
    locator: NonBlank
    item_code: str | None
    reason: NonBlank
    reason_text: NonBlank


class _BudgetTotal(_WireSubset):
    source: _BudgetSource
    total: _BudgetMoney | None
    totals_by_currency: tuple[_BudgetMoney, ...]
    exclusions: tuple[_BudgetExclusion, ...]


class _BudgetLine(_WireSubset):
    item_code: NonBlank
    contracted: _BudgetMoney | None
    forecast: _BudgetMoney | None
    contracted_evidence: _BudgetLocation | None
    forecast_evidence: _BudgetLocation | None


class _BudgetSummary(_WireSubset):
    project_id: UUID
    status: Literal["comparable", "not_comparable", "partial"]
    reason: str | None
    contracted: _BudgetTotal | None
    forecast: _BudgetTotal | None
    top_deviations: tuple[_BudgetLine, ...]


def _total_source(
    value: _BudgetTotal | None, pin: RevisionEvidence | None, cutoff: datetime
) -> RevisionEvidence | None:
    return _pinned(pin, value.source.revision_id, cutoff) if value is not None else None


def _amount(value: _BudgetMoney | None, source: RevisionEvidence | None) -> MoneyEvidence | None:
    return (
        MoneyEvidence(amount=value.amount, currency=value.currency, source=source)
        if value is not None and source is not None
        else None
    )


def _line_amount(
    value: _BudgetMoney | None, location: _BudgetLocation | None, source: RevisionEvidence | None
) -> MoneyEvidence | None:
    if location is None or source is None or location.revision_id != source.revision_id:
        return None
    return _amount(value, source.model_copy(update={"locator": location.locator}))


def _budget_exclusions(
    value: _BudgetTotal | None, side: Literal["contracted", "forecast"]
) -> tuple[BudgetExclusion, ...]:
    return (
        tuple(BudgetExclusion(side=side, **item.model_dump()) for item in value.exclusions)
        if value is not None
        else ()
    )


def project_budget_summary(
    payload: object,
    *,
    scope: SourceScope,
    authority: BudgetAuthority | None,
    cutoff: datetime,
) -> BudgetComparison | None:
    """Use the #1442 summary without converting partial subtotals or source selections into scores."""
    if authority is not None and authority.scope != scope:
        return None
    try:
        summary = _BudgetSummary.model_validate(payload)
    except ValidationError:
        return None
    if summary.project_id != scope.project_id:
        return None
    context = authority if authority is not None else BudgetAuthority(scope=scope)
    before, after = summary.contracted, summary.forecast
    before_pin = _total_source(before, context.contracted_source, cutoff)
    after_pin = _total_source(after, context.forecast_source, cutoff)
    contracted_pin = before_pin if context.contracted_approved else None
    forecast_pin = after_pin if context.forecast_validated else None
    if (
        contracted_pin is not None
        and forecast_pin is not None
        and contracted_pin.revision_id == forecast_pin.revision_id
    ):
        # One selected revision cannot establish a second forecast revision.
        forecast_pin = None
    contracted = _amount(before.total, contracted_pin) if before is not None else None
    forecast = _amount(after.total, forecast_pin) if after is not None else None
    exclusions = _budget_exclusions(before, "contracted") + _budget_exclusions(after, "forecast")
    partial = summary.status == "partial" or (summary.status == "comparable" and bool(exclusions))
    comparable = summary.status == "comparable" and not partial
    mixed = summary.reason in {"mixed_currencies", "currency_mismatch"} or any(
        side is not None and len(side.totals_by_currency) > 1 for side in (before, after)
    )
    return BudgetComparison(
        contracted=contracted,
        forecast=forecast,
        contracted_source=before_pin,
        forecast_source=after_pin,
        scope_reconciled=context.scope_reconciled,
        tax_basis_matches=context.tax_basis_matches,
        history=context.history,
        forecast_update_due_at=context.forecast_update_due_at,
        totals_complete=comparable,
        partial=partial,
        mixed_currencies=mixed,
        exclusions=exclusions,
        lines=tuple(
            BudgetLine(
                id=row.item_code,
                contracted=_line_amount(row.contracted, row.contracted_evidence, contracted_pin),
                forecast=_line_amount(row.forecast, row.forecast_evidence, forecast_pin),
            )
            for row in summary.top_deviations
        )
        if comparable and contracted is not None and forecast is not None
        else (),
    )
