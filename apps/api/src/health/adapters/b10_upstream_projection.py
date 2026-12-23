"""TS-UD-HEALTH-B10-005: source projections for the Plazos and Budget contracts.

The snapshot writers use the projections for tenant-scoped observations.
Scorable evidence requires a separately resolved authority. A serialized
response alone cannot approve a baseline or validate a forecast.
"""

import re
from datetime import date, datetime
from decimal import Decimal
from fractions import Fraction
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError

from src.health.domain.b10 import (
    BaselineHistory,
    BudgetComparison,
    BudgetExclusion,
    BudgetLine,
    ContractClauseReference,
    Currency,
    DatedEvidence,
    Milestone,
    MoneyEvidence,
    NonBlank,
    RevisionEvidence,
    ScheduleComparison,
    unique_ids,
)
from src.health.domain.b10 import (
    BuyerReferenceMissingReason as MissingReference,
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
    clause_code: NonBlank | None = None
    activity_code: NonBlank | None = None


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


class BudgetSourceLine(_Authority):
    """One leaf from #1442's repository snapshot, not from its top-ten summary."""

    item_code: NonBlank
    amount: Decimal = Field(allow_inf_nan=False)
    currency: Currency
    locator: NonBlank


class BudgetLineInventory(_Authority):
    contracted_revision: UUID
    forecast_revision: UUID
    contracted: tuple[BudgetSourceLine, ...] = Field(max_length=10_000)
    forecast: tuple[BudgetSourceLine, ...] = Field(max_length=10_000)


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
    title: NonBlank | None = None
    due_date: date | None
    unresolved_reason: str | None = None
    evidence: _DeadlineEvidence


class _Deadlines(_WireSubset):
    items: tuple[_Deadline, ...]


def _pinned(
    source: RevisionEvidence | None, revision_id: UUID, cutoff: datetime
) -> RevisionEvidence | None:
    if source is None or source.revision_id != revision_id or source.observed_at > cutoff:
        return None
    return source


def _deadline_source(
    row: _Deadline | None, approval: RevisionEvidence, cutoff: datetime
) -> RevisionEvidence | None:
    if (
        row is None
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
    return approval.model_copy(update={"locator": f"p. {pages}, cláusula {evidence.clause_id}"})


def _due(
    row: _Deadline | None, approval: RevisionEvidence, cutoff: datetime
) -> DatedEvidence | None:
    source = _deadline_source(row, approval, cutoff)
    if row is None or row.due_date is None or source is None:
        return None
    return DatedEvidence(date=row.due_date, source=source)


def _relative(
    row: _Deadline | None, approval: RevisionEvidence, cutoff: datetime
) -> RevisionEvidence | None:
    if row is None or row.due_date is not None or row.unresolved_reason != "relative_to_event":
        return None
    return _deadline_source(row, approval, cutoff)


_INTERNAL_ID = re.compile(r"\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b", re.I)


def _buyer_reference(value: str | None) -> str | None:
    return value if value and not _INTERNAL_ID.search(value) else None


def _project_milestone(
    row: _Deadline | None, approved: ApprovedMilestone, cutoff: datetime
) -> Milestone:
    due = _due(row, approved.contract_revision, cutoff)
    relative = _relative(row, approved.contract_revision, cutoff)
    pinned = row is not None and (due is not None or relative is not None)
    valid_activity = any(
        value is not None and value.source.observed_at <= cutoff
        for value in (approved.forecast, approved.actual)
    )
    title = _buyer_reference(row.title) if pinned and row is not None else None
    clause_number = _buyer_reference(approved.clause_code)
    clause = (
        ContractClauseReference(
            number=clause_number, page=row.evidence.page, page_end=row.evidence.page_end
        )
        if pinned and row is not None and clause_number
        else None
    )
    activity = (
        _buyer_reference(approved.activity_code) if pinned and valid_activity and due else None
    )
    unverified = MissingReference.CONTRACT_REFERENCE_UNVERIFIED
    return Milestone(
        id=str(approved.deadline_id),
        due=due,
        actual=approved.actual,
        forecast=approved.forecast,
        linked=approved.linked,
        relative_contract_source=relative,
        milestone_title=title,
        milestone_title_missing_reason=None
        if title
        else (MissingReference.MILESTONE_TITLE_MISSING if pinned else unverified),
        clause_reference=clause,
        clause_reference_missing_reason=None
        if clause
        else (MissingReference.CLAUSE_REFERENCE_MISSING if pinned else unverified),
        activity_code=activity,
        activity_code_missing_reason=None
        if activity
        else (
            MissingReference.ACTIVITY_NOT_APPLICABLE
            if relative
            else MissingReference.APPROVED_ACTIVITY_MISSING
            if pinned
            else unverified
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
        _project_milestone(rows.get(item.deadline_id), item, cutoff)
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
        and all(
            item.due is not None or item.relative_contract_source is not None for item in milestones
        ),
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
    line_count: int = Field(ge=0, le=10_000)
    is_partial: bool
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


def _inventory_side(
    rows: tuple[BudgetSourceLine, ...],
    pin: RevisionEvidence,
) -> dict[str, MoneyEvidence]:
    return {
        row.item_code: MoneyEvidence(
            amount=row.amount,
            currency=row.currency,
            source=pin.model_copy(update={"locator": row.locator}),
        )
        for row in rows
    }


def _summary_side(
    rows: tuple[_BudgetLine, ...],
    pin: RevisionEvidence,
    side: Literal["contracted", "forecast"],
) -> dict[str, MoneyEvidence]:
    evidence = {}
    for row in rows:
        if side == "contracted":
            money = _line_amount(row.contracted, row.contracted_evidence, pin)
        else:
            money = _line_amount(row.forecast, row.forecast_evidence, pin)
        if money is not None:
            evidence[row.item_code] = money
    return evidence


def _covers_total(rows: dict[str, MoneyEvidence], total: _BudgetTotal) -> bool:
    return (
        total.total is not None
        and total.line_count > 0
        and len(rows) == total.line_count
        and all(row.currency == total.total.currency for row in rows.values())
        and sum((Fraction(row.amount) for row in rows.values()), Fraction(0))
        == Fraction(total.total.amount)
    )


def _complete_budget_lines(
    summary: _BudgetSummary,
    before: _BudgetTotal,
    after: _BudgetTotal,
    contracted_pin: RevisionEvidence,
    forecast_pin: RevisionEvidence,
    inventory: BudgetLineInventory | None,
) -> tuple[BudgetLine, ...] | None:
    if inventory is None:
        # A small summary can contain every line; prove that rather than assume it.
        if not unique_ids([row.item_code for row in summary.top_deviations]):
            return None
        contracted = _summary_side(summary.top_deviations, contracted_pin, "contracted")
        forecast = _summary_side(summary.top_deviations, forecast_pin, "forecast")
    else:
        if (
            inventory.contracted_revision != contracted_pin.revision_id
            or inventory.forecast_revision != forecast_pin.revision_id
            or not unique_ids([row.item_code for row in inventory.contracted])
            or not unique_ids([row.item_code for row in inventory.forecast])
        ):
            return None
        contracted = _inventory_side(inventory.contracted, contracted_pin)
        forecast = _inventory_side(inventory.forecast, forecast_pin)
    if not _covers_total(contracted, before) or not _covers_total(forecast, after):
        return None
    lines = []
    for key in sorted(contracted.keys() | forecast.keys()):
        code = _buyer_reference(key)
        lines.append(
            BudgetLine(
                id=key,
                item_code=code,
                item_code_missing_reason=None
                if code
                else MissingReference.COMMERCIAL_ITEM_CODE_MISSING,
                contracted=contracted.get(key),
                forecast=forecast.get(key),
            )
        )
    return tuple(lines)


def project_budget_summary(
    payload: object,
    *,
    scope: SourceScope,
    authority: BudgetAuthority | None,
    cutoff: datetime,
    inventory: BudgetLineInventory | None = None,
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
    # A marked partial source may not contribute a subtotal, even if an
    # upstream regression populated `total`. Preserve not-comparable reasons.
    before_partial = before is not None and (before.is_partial or bool(before.exclusions))
    after_partial = after is not None and (after.is_partial or bool(after.exclusions))
    contracted = (
        _amount(before.total, contracted_pin) if before is not None and not before_partial else None
    )
    forecast = (
        _amount(after.total, forecast_pin) if after is not None and not after_partial else None
    )
    exclusions = _budget_exclusions(before, "contracted") + _budget_exclusions(after, "forecast")
    partial = summary.status == "partial" or (
        summary.status == "comparable" and (before_partial or after_partial)
    )
    comparable = summary.status == "comparable" and not partial
    mixed = summary.reason in {"mixed_currencies", "currency_mismatch"} or any(
        side is not None and len(side.totals_by_currency) > 1 for side in (before, after)
    )
    lines = None
    if (
        comparable
        and before is not None
        and after is not None
        and contracted_pin is not None
        and forecast_pin is not None
    ):
        lines = _complete_budget_lines(
            summary, before, after, contracted_pin, forecast_pin, inventory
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
        totals_complete=comparable and lines is not None,
        partial=partial,
        mixed_currencies=mixed,
        exclusions=exclusions,
        lines=lines or (),
    )
