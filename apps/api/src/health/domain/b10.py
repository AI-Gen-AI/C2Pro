"""TS-UD-HEALTH-B10-001: typed ADR-036 trusted-input and snapshot contracts."""

from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Generic, Literal, TypeVar
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints

NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Currency = Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)


class RevisionEvidence(_Frozen):
    """A published source revision and its locator, available since observed_at."""

    revision_id: UUID
    locator: NonBlank
    observed_at: AwareDatetime


class DatedEvidence(_Frozen):
    date: date
    source: RevisionEvidence


class MoneyEvidence(_Frozen):
    amount: Decimal
    currency: Currency
    source: RevisionEvidence


class BaselineHistory(_Frozen):
    original: RevisionEvidence
    contractual_change: RevisionEvidence | None = None
    internal_replan: RevisionEvidence | None = None


RELATIVE_MILESTONE_REASON = "Plazo sin fecha fija: depende de un hito"


class BuyerReferenceMissingReason(StrEnum):
    CONTRACT_REFERENCE_UNVERIFIED = "contract_reference_unverified"
    MILESTONE_TITLE_MISSING = "milestone_title_missing"
    CLAUSE_REFERENCE_MISSING = "clause_reference_missing"
    APPROVED_ACTIVITY_MISSING = "approved_activity_missing"
    ACTIVITY_NOT_APPLICABLE = "activity_not_applicable"
    COMMERCIAL_ITEM_CODE_MISSING = "commercial_item_code_missing"


class ContractClauseReference(_Frozen):
    number: NonBlank
    page: int = Field(ge=1)
    page_end: int = Field(ge=1)


class Milestone(_Frozen):
    id: NonBlank
    due: DatedEvidence | None = None
    forecast: DatedEvidence | None = None
    actual: DatedEvidence | None = None
    linked: bool = True
    relative_contract_source: RevisionEvidence | None = None
    milestone_title: NonBlank | None = None
    milestone_title_missing_reason: BuyerReferenceMissingReason | None = None
    clause_reference: ContractClauseReference | None = None
    clause_reference_missing_reason: BuyerReferenceMissingReason | None = None
    activity_code: NonBlank | None = None
    activity_code_missing_reason: BuyerReferenceMissingReason | None = None


class ScheduleComparison(_Frozen):
    approved_baseline: RevisionEvidence | None = None
    history: BaselineHistory | None = None
    forecast_update_due_at: AwareDatetime | None = None
    milestones: tuple[Milestone, ...] = ()
    inventory_complete: bool = False
    completion_milestone_id: NonBlank | None = None


class BudgetLine(_Frozen):
    id: NonBlank
    item_code: NonBlank | None = None
    item_code_missing_reason: BuyerReferenceMissingReason | None = None
    contracted: MoneyEvidence | None = None
    forecast: MoneyEvidence | None = None


class BudgetExclusion(_Frozen):
    side: Literal["contracted", "forecast"]
    scope: Literal["sheet", "row"]
    sheet: NonBlank
    locator: NonBlank
    item_code: str | None = None
    reason: NonBlank
    reason_text: NonBlank


class BudgetComparison(_Frozen):
    contracted: MoneyEvidence | None = None
    forecast: MoneyEvidence | None = None
    contracted_source: RevisionEvidence | None = None
    forecast_source: RevisionEvidence | None = None
    exclusions: tuple[BudgetExclusion, ...] = ()
    history: BaselineHistory | None = None
    forecast_update_due_at: AwareDatetime | None = None
    partial: bool = False
    totals_complete: bool = False
    scope_reconciled: bool = False
    tax_basis_matches: bool = False
    mixed_currencies: bool = False
    lines: tuple[BudgetLine, ...] = ()


class Deliverable(_Frozen):
    id: NonBlank
    critical: bool
    due: DatedEvidence | None = None
    forecast_acceptance: DatedEvidence | None = None
    actual_acceptance: DatedEvidence | None = None
    linked: bool = True


class DeliverablesRegister(_Frozen):
    baseline: RevisionEvidence | None = None
    acceptance_register: RevisionEvidence | None = None
    history: BaselineHistory | None = None
    forecast_update_due_at: AwareDatetime | None = None
    no_due_evidence: RevisionEvidence | None = None
    complete: bool = False
    deliverables: tuple[Deliverable, ...] = ()


class ControlOutcome(StrEnum):
    PASS = "pass"
    FAIL = "fail"
    VERIFIED_ABSENT = "verified_absent"
    UNKNOWN = "unknown"
    NOT_APPLICABLE = "not_applicable"


class ControlCheck(_Frozen):
    id: NonBlank
    outcome: ControlOutcome
    # Fixed by the approved control matrix, not inferred from a finding's severity.
    critical: bool | None = None
    evidence: tuple[RevisionEvidence, ...] = ()


class ContractReview(_Frozen):
    approved_contract: RevisionEvidence | None = None
    history: BaselineHistory | None = None
    controls: tuple[ControlCheck, ...] = ()


class B10Inputs(_Frozen):
    schedule: ScheduleComparison | None = None
    cost: BudgetComparison | None = None
    deliverables: DeliverablesRegister | None = None
    contract_v1: ContractReview | None = None


class PilotThresholds(_Frozen):
    schedule_delay_days: int = Field(default=30, gt=0)
    cost_overrun: Decimal = Field(default=Decimal("0.10"), gt=0)
    late_critical_deliverable_cap: int = Field(default=59, ge=0, le=100)
    critical_contract_failure_cap: int = Field(default=39, ge=0, le=100)
    critical_weight: int = Field(default=3, gt=0)
    normal_weight: int = Field(default=1, gt=0)


PILOT_THRESHOLDS = PilotThresholds()
FORMULA_VERSION: Literal["adr-036-pilot-v1"] = "adr-036-pilot-v1"
CONTROL_CATALOG_VERSION: Literal["c2pro-epc-core-1.1"] = "c2pro-epc-core-1.1"


class AppliedCapCode(StrEnum):
    LATE_CRITICAL_DELIVERABLE = "late_critical_deliverable"
    CRITICAL_CONTRACT_FAILURE = "critical_contract_failure"


class AppliedCap(_Frozen):
    code: AppliedCapCode
    limit: int = Field(ge=0, le=100)
    evidence_ids: tuple[str, ...]


class B10Band(StrEnum):
    HEALTHY = "healthy"
    WATCH = "watch"
    AT_RISK = "at_risk"
    CRITICAL = "critical"
    NO_DATA = "no_data"


class B10Reason(StrEnum):
    SNAPSHOT_NOT_ASSESSED = "snapshot_not_assessed"
    SCHEDULE_MISSING = "schedule_missing"
    SCHEDULE_BASELINE_MISSING = "schedule_baseline_missing"
    MILESTONE_EVIDENCE_INCOMPLETE = "milestone_evidence_incomplete"
    FORECAST_CADENCE_UNKNOWN = "forecast_cadence_unknown"
    FORECAST_EXPIRED = "forecast_expired"
    BUDGET_CONTRACTED_MISSING = "budget_contracted_missing"
    BUDGET_FORECAST_MISSING = "budget_forecast_missing"
    BUDGET_TOTAL_INCOMPLETE = "budget_total_incomplete"
    BUDGET_SCOPE_MISMATCH = "budget_scope_mismatch"
    BUDGET_TAX_BASIS_MISMATCH = "budget_tax_basis_mismatch"
    BUDGET_CURRENCY_MISMATCH = "budget_currency_mismatch"
    CONTRACTED_TOTAL_NOT_POSITIVE = "contracted_total_not_positive"
    DELIVERABLES_MISSING = "deliverables_missing"
    DELIVERABLES_EVIDENCE_INCOMPLETE = "deliverables_evidence_incomplete"
    DELIVERABLES_NONE_DUE = "deliverables_none_due"
    CONTRACT_MISSING = "contract_missing"
    CONTRACT_CONTROLS_INCOMPLETE = "contract_controls_incomplete"
    CONTRACT_CONTROLS_NONE_APPLY = "contract_controls_none_apply"
    SCHEDULE_SCORED = "schedule_scored"
    COST_SCORED = "cost_scored"
    DELIVERABLES_SCORED = "deliverables_scored"
    CONTRACT_SCORED = "contract_scored"


class MilestoneAudit(Milestone):
    exclusion_reason: Literal["Plazo sin fecha fija: depende de un hito"] | None = None
    comparison_basis: Literal["actual", "forecast"] | None = None
    delay_days: int | None = Field(default=None, ge=0)


class ScheduleAudit(ScheduleComparison):
    coverage: Literal["complete", "partial", "insufficient"] = "insufficient"
    milestones: tuple[MilestoneAudit, ...] = ()
    delay_threshold_days: int = Field(gt=0)
    largest_delay_days: int | None = Field(default=None, ge=0)


class BudgetLineAudit(BudgetLine):
    deviation_amount: Decimal | None = None


class CostAudit(BudgetComparison):
    lines: tuple[BudgetLineAudit, ...] = ()
    overrun_threshold: Decimal = Field(gt=0)
    deviation_amount: Decimal | None = None
    deviation_ratio: Decimal | None = None
    currency: Currency | None = None


class DeliverableAudit(Deliverable):
    comparison_basis: Literal["actual", "forecast"] | None = None
    delay_days: int | None = Field(default=None, ge=0)
    weight: int | None = Field(default=None, gt=0)


class DeliverablesAudit(DeliverablesRegister):
    deliverables: tuple[DeliverableAudit, ...] = ()
    critical_weight: int = Field(gt=0)
    normal_weight: int = Field(gt=0)
    critical_late_cap: int = Field(ge=0, le=100)
    total_weight: int | None = Field(default=None, gt=0)
    on_time_weight: int | None = Field(default=None, ge=0)
    uncapped_score: float | None = Field(default=None, ge=0, le=100)
    late_critical_ids: tuple[str, ...] = ()


class ContractAudit(ContractReview):
    control_catalog_version: Literal["c2pro-epc-core-1.1"] = CONTROL_CATALOG_VERSION
    critical_weight: int = Field(gt=0)
    normal_weight: int = Field(gt=0)
    critical_failure_cap: int = Field(ge=0, le=100)
    total_weight: int | None = Field(default=None, gt=0)
    compliant_weight: int | None = Field(default=None, ge=0)
    uncapped_score: float | None = Field(default=None, ge=0, le=100)
    unknown_controls: tuple[str, ...] = ()
    critical_failure_ids: tuple[str, ...] = ()


_Audit = TypeVar("_Audit", bound=_Frozen)


class B10Dimension(_Frozen, Generic[_Audit]):
    score: float | None = Field(ge=0, le=100)
    band: B10Band
    reason_code: B10Reason
    reason_text: NonBlank
    confidence: Literal["verified", "insufficient"]
    inputs: _Audit
    caps_applied: tuple[AppliedCap, ...] = ()
    formula_version: Literal["adr-036-pilot-v1"] = FORMULA_VERSION


class B10Report(_Frozen):
    cutoff: AwareDatetime
    schedule: B10Dimension[ScheduleAudit]
    cost: B10Dimension[CostAudit]
    deliverables: B10Dimension[DeliverablesAudit]
    contract_v1: B10Dimension[ContractAudit]


def unique_ids(ids: Sequence[str]) -> bool:
    return len(ids) == len(set(ids))
