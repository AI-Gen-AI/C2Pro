"""Review orchestration: reserve before generation, settle before returning."""
from __future__ import annotations

import logging
import time
from collections.abc import Callable

from .contracts import (
    InvalidReviewOutput,
    OutputTruncated,
    ProviderOutcomeUnknown,
    ProviderUsageObservation,
    ReviewProvider,
    ReviewReceipt,
    ReviewResult,
    ReviewTask,
    T,
)
from .spend import (
    N4Findings,
    ReplayedReview,
    ReservationGrant,
    ReviewReconciliation,
    SpendLedger,
    SpendRecord,
)

_log = logging.getLogger(__name__)


def _existing(record: SpendRecord) -> ReplayedReview | ReviewReconciliation:
    if record.status == "SETTLED" and record.findings is not None and not record.blocked_reason:
        return ReplayedReview(record)
    return ReviewReconciliation(record)


def _log_call(
    task: ReviewTask, attempt: int, estimated: int, limit: int,
    started: float, receipt: ReviewReceipt | None,
    observed: ProviderUsageObservation | None = None,
) -> None:
    _log.info("review_provider_call", extra={
        "model": task.model,
        "idempotency_key": task.key(attempt),
        "estimated_input_tokens": estimated,
        "reserved_output_tokens": limit,
        "actual_input_tokens": receipt.input_tokens if receipt else (
            observed.input_tokens if observed else None),
        "actual_output_tokens": receipt.output_tokens if receipt else (
            observed.output_tokens if observed else None),
        "observed_model": receipt.model if receipt else (observed.model if observed else None),
        "observed_provider": receipt.provider if receipt else (observed.provider if observed else None),
        "cost_usd": str(receipt.cost_usd) if receipt else None,
        "latency_ms": receipt.latency_ms if receipt else int((time.monotonic() - started) * 1000),
        "finish_reason": receipt.finish_reason if receipt else "unknown",
    })


class ReviewService:
    def __init__(self, provider: ReviewProvider, ledger: SpendLedger) -> None:
        self.provider = provider
        self.ledger = ledger

    async def _mark_unknown_after_failure(
        self, task: ReviewTask, attempt: int, grant: ReservationGrant,
        observed_usage: ProviderUsageObservation | None,
    ) -> None:
        """Best effort before re-raising; never mask the original exception."""
        try:
            await self.ledger.settle(
                task, attempt, grant, receipt=None, failure_reason="UNCERTAIN_HOLD",
                observed_usage=observed_usage,
            )
        except BaseException:
            # The commit may have completed just before cancellation. The
            # real ledger refuses to reopen it. Check before reporting an orphan.
            try:
                current = await self.ledger.lookup(task, attempt)
                if current is not None and current.status in ("SETTLED", "UNKNOWN"):
                    return
            except BaseException:
                pass
            # No exception, traceback, prompt, source or provider data in this
            # recovery record. An operator can find the orphan by this key.
            _log.error("review_reservation_unknown_failed", extra={"idempotency_key": task.key(attempt)})

    async def execute(
        self, *, task: ReviewTask, system_prompt: str, user_prompt: str,
        output_schema: type[T], max_output_tokens: int,
        map_findings: Callable[[T], N4Findings],
        directed_attempt: int | None = None,
    ) -> ReviewResult[T] | ReplayedReview | ReviewReconciliation:
        """The caller supplies N4 mapping (WP3); no standalone generic cache.

        A replay never counts or calls the provider. A crashed in-flight
        reservation remains a reconciliation hold. Only a known billed length
        stop permits the original invocation one further reserved attempt.
        """
        route = self.provider.route
        if (
            task.model != route.model or type(max_output_tokens) is not int
            or not 0 < max_output_tokens <= route.output_tokens
        ):
            raise ValueError("request does not match approved route")
        if directed_attempt is not None and (
            task.step != "n4-global-coverage" or directed_attempt not in (3, 4)
        ):
            raise ValueError("directed recovery requires a bounded global task")
        attempts = (directed_attempt,) if directed_attempt is not None else (1, 2)
        for attempt in reversed(attempts):
            existing = await self.ledger.lookup(task, attempt)
            if existing is not None:
                return _existing(existing)
        limit = max_output_tokens
        for attempt in attempts:
            estimated = await self.provider.count_tokens(
                system_prompt=system_prompt, user_prompt=user_prompt,
                output_schema=output_schema, model=task.model, max_output_tokens=limit,
            )
            maximum = route.reserve(estimated, limit)
            grant = await self.ledger.reserve(task, attempt, maximum)
            if grant.replay:
                return _existing(grant.record)
            closed = False
            observed_usage: ProviderUsageObservation | None = None
            try:
                started = time.monotonic()
                try:
                    result = await self.provider.review(
                        system_prompt=system_prompt, user_prompt=user_prompt,
                        output_schema=output_schema, model=task.model, max_output_tokens=limit,
                    )
                except OutputTruncated as exc:
                    receipt = exc.receipt
                    _log_call(task, attempt, estimated, limit, started, receipt)
                    record = await self.ledger.settle(
                        task, attempt, grant, receipt=receipt, failure_reason="REVIEW_OUTPUT_TRUNCATED",
                    )
                    closed = True
                    if record.status != "SETTLED" or record.blocked_reason != "REVIEW_OUTPUT_TRUNCATED":
                        return _existing(record)
                    doubled = min(2 * limit, route.output_tokens)
                    if attempt == attempts[-1] or doubled == limit:
                        raise
                    limit = doubled
                    continue
                except InvalidReviewOutput as exc:
                    _log_call(task, attempt, estimated, limit, started, exc.receipt)
                    record = await self.ledger.settle(
                        task, attempt, grant, receipt=exc.receipt,
                        failure_reason="INVALID_PROVIDER_ENVELOPE",
                    )
                    closed = True
                    return _existing(record)
                except ProviderOutcomeUnknown as exc:
                    observed_usage = exc.observation
                    _log_call(task, attempt, estimated, limit, started, None, exc.observation)
                    record = await self.ledger.settle(
                        task, attempt, grant, receipt=None, failure_reason="UNCERTAIN_HOLD",
                        observed_usage=exc.observation,
                    )
                    closed = True
                    return _existing(record)
                except BaseException:
                    # A cancellation/interrupt or unexpected provider exception
                    # is potentially billable. Its cleanup is outside this block.
                    _log_call(task, attempt, estimated, limit, started, None)
                    raise
                _log_call(task, attempt, estimated, limit, started, result.receipt)
                try:
                    findings = map_findings(result.output)
                    if not isinstance(findings, N4Findings):
                        raise TypeError("expected N4Findings")
                except Exception:
                    record = await self.ledger.settle(
                        task, attempt, grant, receipt=result.receipt,
                        failure_reason="INVALID_PROVIDER_ENVELOPE",
                    )
                    closed = True
                    return _existing(record)
                record = await self.ledger.settle(
                    task, attempt, grant, receipt=result.receipt, findings=findings,
                )
                closed = True
                if record.status != "SETTLED" or record.findings is None or record.blocked_reason:
                    return _existing(record)
                return result
            except BaseException:
                if not closed:
                    await self._mark_unknown_after_failure(task, attempt, grant, observed_usage)
                raise
        raise AssertionError("bounded review attempts exhausted")
