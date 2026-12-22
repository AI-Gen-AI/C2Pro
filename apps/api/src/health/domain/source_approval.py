"""The business use a human approves along with an exact source revision."""

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, model_validator

Key = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class _Approval(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class MilestoneLink(_Approval):
    key: Key
    clause_code: Key
    quote_contains: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=5, max_length=240)
    ]
    completion: bool = False


class ScheduleBaselineUse(_Approval):
    role: Literal["schedule_baseline"]
    contract_document_id: UUID
    milestones: Annotated[tuple[MilestoneLink, ...], Field(min_length=1, max_length=200)]

    @model_validator(mode="after")
    def unique_inventory(self) -> "ScheduleBaselineUse":
        if (
            len({m.key for m in self.milestones}) != len(self.milestones)
            or sum(m.completion for m in self.milestones) != 1
        ):
            raise ValueError("unique milestone keys and exactly one completion link are required")
        return self


class ScheduleForecastUse(_Approval):
    role: Literal["schedule_forecast"]
    baseline_revision_id: UUID
    valid_until: AwareDatetime


class ContractedBudgetUse(_Approval):
    role: Literal["budget_contracted"]
    contract_revision_id: UUID
    scope_key: Key
    tax_basis: Literal["net", "gross"]


class BudgetForecastUse(_Approval):
    role: Literal["budget_forecast"]
    contracted_revision_id: UUID
    scope_key: Key
    tax_basis: Literal["net", "gross"]
    valid_until: AwareDatetime


HealthSourceUse = Annotated[
    ScheduleBaselineUse | ScheduleForecastUse | ContractedBudgetUse | BudgetForecastUse,
    Field(discriminator="role"),
]


class ApprovedScheduleRow(_Approval):
    key: Key
    date: date
    locator: Key
    basis: Literal["actual", "forecast", "reference"]


class ApprovedBudgetRow(_Approval):
    item_code: str
    description: str | None = None
    amount: Annotated[Decimal, Field(allow_inf_nan=False)]
    currency: str
    sheet: str | None = None
    cell: str | None = None
    locator: str
