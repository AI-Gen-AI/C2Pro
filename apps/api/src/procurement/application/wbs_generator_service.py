"""Retired prototype for unscoped documentary WBS generation."""

from src.core.ai.document_egress_policy import EgressBlocked


class WBSGenerationService:
    """The former direct SDK graph had no approved documentary receiver."""

    def __init__(self, llm: object):  # noqa: ARG002 - preserve the public constructor
        pass

    def run(self, contract_text: str) -> dict[str, object]:  # noqa: ARG002
        # Fail before the input reaches either LangGraph tracing or the provider.
        raise EgressBlocked()
