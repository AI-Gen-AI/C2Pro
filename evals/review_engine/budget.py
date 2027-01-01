"""WP7 budget policy, shared with the paid producer (no I/O)."""

from decimal import Decimal
from enum import Enum


class BudgetDecision(str, Enum):
    ALLOW = "ALLOW"
    PAUSE = "FOUNDER_DECISION"
    BLOCK = "BLOCK"


def money(value: Decimal | None) -> Decimal:
    if not isinstance(value, Decimal) or not value.is_finite() or value < 0:
        raise ValueError("unverified spend or estimate")
    return value


def budget_decision(spent: Decimal | None, estimate: Decimal | None) -> BudgetDecision:
    total = money(spent) + money(estimate)
    if total > Decimal(15):
        return BudgetDecision.BLOCK
    if total >= Decimal(12):
        return BudgetDecision.PAUSE
    return BudgetDecision.ALLOW


def require_budget(spent: Decimal | None, estimate: Decimal | None) -> None:
    """Raise before any run that is not explicitly admitted."""
    decision = budget_decision(spent, estimate)
    if decision != BudgetDecision.ALLOW:
        raise ValueError(decision.value)
