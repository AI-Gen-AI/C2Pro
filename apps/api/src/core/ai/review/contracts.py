"""Provider-neutral structured review contracts and explicit route pricing."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_CEILING, Decimal
from hashlib import sha256
from typing import Generic, Literal, Protocol, TypeVar
from uuid import UUID

from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)
ProviderName = Literal["openai", "anthropic", "gemini"]
_MICRO = Decimal("0.000001")
_MILLION = Decimal(1_000_000)


@dataclass(frozen=True)
class ReviewRoute:
    provider: ProviderName
    model: str
    context_tokens: int
    output_tokens: int
    input_usd_m: Decimal
    output_usd_m: Decimal
    long_context_threshold_tokens: int | None = None
    long_input_usd_m: Decimal | None = None
    long_output_usd_m: Decimal | None = None

    def __post_init__(self) -> None:
        if (
            self.provider not in ("openai", "anthropic", "gemini")
            or not self.model
            or not all(c.isascii() and (c.isalnum() or c in "_.-:") for c in self.model)
            or type(self.context_tokens) is not int
            or type(self.output_tokens) is not int
            or not 0 < self.output_tokens <= self.context_tokens
            or any(not p.is_finite() or p <= 0 for p in (self.input_usd_m, self.output_usd_m))
        ):
            raise ValueError("review requires an explicitly priced, bounded route")
        threshold = self.long_context_threshold_tokens
        input_price = self.long_input_usd_m
        output_price = self.long_output_usd_m
        if threshold is None and input_price is None and output_price is None:
            return
        if (
            type(threshold) is not int or not 0 < threshold < self.context_tokens
            or input_price is None or output_price is None
            or any(not p.is_finite() or p <= 0 for p in (input_price, output_price))
        ):
            raise ValueError("long-context pricing requires a complete, bounded tier")

    def charge(self, input_tokens: int, output_tokens: int) -> Decimal:
        if any(type(n) is not int or n < 0 for n in (input_tokens, output_tokens)):
            raise ValueError("invalid provider token count")
        input_price, output_price = self.input_usd_m, self.output_usd_m
        if (
            self.long_context_threshold_tokens is not None
            and input_tokens > self.long_context_threshold_tokens
        ):
            # A long context uses its tariff for the WHOLE request (both token
            # directions), not just for the tokens above the threshold.
            assert self.long_input_usd_m is not None and self.long_output_usd_m is not None
            input_price, output_price = self.long_input_usd_m, self.long_output_usd_m
        return (input_tokens * input_price + output_tokens * output_price) / _MILLION

    def reserve(self, input_tokens: int, output_limit: int) -> Decimal:
        if not 0 < output_limit <= self.output_tokens:
            raise ValueError("output limit exceeds verified route")
        if input_tokens + output_limit > self.context_tokens:
            raise ValueError("estimated request exceeds verified context")
        return (self.charge(input_tokens, output_limit) * Decimal("1.10")).quantize(
            _MICRO, rounding=ROUND_CEILING
        )


@dataclass(frozen=True)
class ReviewReceipt:
    provider: ProviderName
    model: str
    input_tokens: int
    output_tokens: int
    cost_usd: Decimal
    finish_reason: str
    latency_ms: int
    provider_request_id: str | None = None

    def __post_init__(self) -> None:
        if any(type(n) is not int or n < 0 for n in (
            self.input_tokens, self.output_tokens, self.latency_ms
        )) or not self.cost_usd.is_finite() or self.cost_usd < 0:
            raise ValueError("invalid provider receipt")


@dataclass(frozen=True)
class ReviewResult(Generic[T]):
    output: T
    receipt: ReviewReceipt


class ReviewProviderError(RuntimeError):
    """Sanitized failure; a known receipt must still be charged."""

    def __init__(self, receipt: ReviewReceipt | None = None) -> None:
        super().__init__(type(self).__name__)
        self.receipt = receipt


class OutputTruncated(ReviewProviderError):
    """Length-limited output is never accepted as a partial result."""


class InvalidReviewOutput(ReviewProviderError):
    """The provider returned no valid complete structured output."""


@dataclass(frozen=True)
class ProviderUsageObservation:
    """Observed metadata without an accredited tariff; never a billed receipt."""
    provider: ProviderName
    model: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    provider_request_id: str | None = None


class ProviderOutcomeUnknown(ReviewProviderError):
    """No authoritative usage receipt was available."""

    def __init__(self, observation: ProviderUsageObservation | None = None) -> None:
        super().__init__()
        self.observation = observation


class ReviewProvider(Protocol):
    route: ReviewRoute

    async def count_tokens(
        self, *, system_prompt: str, user_prompt: str,
        output_schema: type[BaseModel], model: str, max_output_tokens: int,
    ) -> int: ...

    async def review(
        self, *, system_prompt: str, user_prompt: str,
        output_schema: type[T], model: str, max_output_tokens: int,
    ) -> ReviewResult[T]: ...


@dataclass(frozen=True)
class ReviewTask:
    run_id: UUID
    document_id: UUID
    step: str
    model: str
    prompt_version: str

    @property
    def attempts(self) -> tuple[int, ...]:
        # Only the versioned whole-document recovery task has two additional
        # paid slots; the original WP1 contract is unchanged for every other task.
        return (1, 2, 3, 4) if self.step == "n4-global-coverage" else (1, 2)

    def key(self, attempt: int = 1) -> str:
        if attempt not in self.attempts:
            raise ValueError("review attempt outside the bounded task")
        if any(not value or ":" in value for value in (self.step, self.prompt_version)):
            raise ValueError("step and prompt_version must be nonempty stable identifiers")
        identity = (
            f"review:{self.run_id}:{self.document_id}:{self.step}:"
            f"{self.model}:{self.prompt_version}"
        )
        return sha256((identity if attempt == 1 else f"{identity}:{attempt}").encode()).hexdigest()


def input_token_delta(estimated: int, billed: int) -> Decimal:
    """Signed relative error against billed input; 0.15 means 15 percent."""
    if type(estimated) is not int or estimated < 0 or type(billed) is not int or billed <= 0:
        raise ValueError("valid estimated and billed input counts required")
    return Decimal(estimated - billed) / Decimal(billed)
