"""Retired prototype for unscoped documentary BOM generation."""

from src.core.ai.document_egress_policy import EgressBlocked
from src.procurement.domain.models import BudgetItem, WBSItem


class BOMBuilderService:
    """The former direct SDK graph had no approved documentary receiver."""

    def __init__(self, llm: object):  # noqa: ARG002 - preserve the public constructor
        pass

    def run(self, wbs_items: list[WBSItem], budget_items: list[BudgetItem]) -> dict[str, object]:  # noqa: ARG002
        # Fail before the input reaches either LangGraph tracing or the provider.
        raise EgressBlocked()
