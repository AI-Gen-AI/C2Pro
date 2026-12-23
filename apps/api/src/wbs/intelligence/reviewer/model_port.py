"""The WBS Reviewer's model boundary (PC-2b.4 #923, PC2B4_OFFLINE_ONLY).

``WBSReviewerModelPort`` is the ONLY way the Reviewer reaches a model. A request carries a validated
task identity, versioned prompt references, the declared model configuration, explicit per-call
limits and already-isolated, anonymised text -- and nothing else: no database session, no
authorization token, no retrieval interface, no WBS mutation service, no human approval action and
no tools. The model returns text; everything it says is validated by the server afterwards.

Live execution is disabled by default. The exact call adapter may run only with the
explicit feature flag and a configured credential. Self-declared synthetic adapters are refused.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol, runtime_checkable
from uuid import UUID

from src.wbs.intelligence.contracts.proposal import PROPOSAL_CONTRACT_VERSION
from src.wbs.intelligence.contracts.run import ModelFingerprint, PromptTemplateRef


class ReviewTask(StrEnum):
    MAP = "wbs_review_map"  # one bounded cluster of the target: findings and proposals
    REDUCE = "wbs_review_reduce"  # the tree-level qualification of the 19 dimensions


@dataclass(frozen=True)
class ModelCallRequest:
    """One model call, fully bounded. Text fields are already isolated and anonymised."""

    task: ReviewTask
    tenant_id: UUID
    project_id: UUID
    run_id: UUID
    call_index: int
    attempt: int
    cluster_id: str | None
    template: PromptTemplateRef
    model: ModelFingerprint
    system: str  # versioned instructions + the untrusted-content isolation preamble (no project text)
    content: str  # isolated DATA blocks only (anonymised excerpts, the target outline)
    excerpt_ids: tuple[str, ...]
    max_input_tokens: int
    max_output_tokens: int
    response_contract: str = PROPOSAL_CONTRACT_VERSION


@dataclass(frozen=True)
class ModelUsage:
    input_tokens: int
    output_tokens: int
    cost_micro_usd: int  # integers only: usage is digested and compared, never floated


@dataclass(frozen=True)
class ModelCallResponse:
    raw: str
    usage: ModelUsage


class ModelTransientError(Exception):
    """A retryable failure (rate limit, timeout). Retried at most ``MAX_RETRIES_CEILING`` times."""


class ModelPermanentError(Exception):
    """A non-retryable failure (refusal, invalid request). Never retried."""


class LiveModelExecutionBlocked(RuntimeError):
    """A non-synthetic model adapter was supplied while live execution is not authorized."""


@runtime_checkable
class WBSReviewerModelPort(Protocol):
    @property
    def is_synthetic(self) -> bool: ...

    @property
    def fingerprint(self) -> ModelFingerprint: ...

    async def complete(self, request: ModelCallRequest) -> ModelCallResponse: ...


def is_synthetic_adapter(model: object) -> bool:
    """True only for the in-memory synthetic adapter itself -- never for a self-declared one.

    An adapter's own ``is_synthetic`` claim is not trusted: the class must be exactly
    ``FakeReviewerModelAdapter`` and its ``complete`` must not be replaced on the instance.
    """
    from src.wbs.intelligence.reviewer.fake_model import FakeReviewerModelAdapter

    return type(model) is FakeReviewerModelAdapter and "complete" not in vars(model)


def require_offline_adapter(model: WBSReviewerModelPort) -> None:
    """Allow exactly the synthetic adapter, or the opted-in, capped, N2-protected transport."""
    if is_synthetic_adapter(model):
        return
    from src.config import settings
    from src.wbs.adapters.ai.live_gateway import LiveWBSReviewerAdapter

    if (type(model) is LiveWBSReviewerAdapter and "complete" not in vars(model)
            and settings.wbs_live_model_enabled and settings.anthropic_api_key):
        return
    raise LiveModelExecutionBlocked(
        "live WBS Reviewer model execution is not authorized for this adapter (PC2B4_OFFLINE_ONLY)")


__all__ = [
    "LiveModelExecutionBlocked",
    "ModelCallRequest",
    "ModelCallResponse",
    "ModelPermanentError",
    "ModelTransientError",
    "ModelUsage",
    "ReviewTask",
    "WBSReviewerModelPort",
    "is_synthetic_adapter",
    "require_offline_adapter",
]
