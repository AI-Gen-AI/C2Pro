"""Review spend port; result storage remains the N4 findings contract."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Protocol
from uuid import UUID

from .contracts import ProviderUsageObservation, ReviewReceipt, ReviewTask


@dataclass(frozen=True)
class N4Findings:
    """WP3 supplies the mapping; this is NOT a generic Pydantic result store."""

    findings: tuple[dict[str, Any], ...]
    unresolved_refs: tuple[str, ...] = ()
    incomplete_reason: str | None = None
    # Private, deterministic coverage checkpoint in the existing N4 window.
    # No raw provider response or new table.
    coverage_snapshot: dict[str, Any] | None = None


@dataclass(frozen=True)
class SpendRecord:
    reservation_id: UUID
    key: str
    status: str
    reserved_usd: Decimal
    spent_usd: Decimal | None = None
    blocked_reason: str | None = None
    findings: N4Findings | None = None
    observed_usage: ProviderUsageObservation | None = None


@dataclass(frozen=True)
class ReservationGrant:
    record: SpendRecord
    replay: bool


class SpendLedger(Protocol):
    async def lookup(self, task: ReviewTask, attempt: int) -> SpendRecord | None: ...

    async def reserve(
        self, task: ReviewTask, attempt: int, maximum_usd: Decimal,
    ) -> ReservationGrant: ...

    async def settle(
        self, task: ReviewTask, attempt: int, grant: ReservationGrant,
        *, receipt: ReviewReceipt | None, findings: N4Findings | None = None,
        failure_reason: str | None = None,
        observed_usage: ProviderUsageObservation | None = None,
    ) -> SpendRecord: ...


class ReviewBudgetExceeded(RuntimeError):
    """No provider invocation was authorized."""


@dataclass(frozen=True)
class ReplayedReview:
    """Existing N4 findings, never reconstructed arbitrary provider JSON."""

    record: SpendRecord


@dataclass(frozen=True)
class ReviewReconciliation:
    """Durable existing receipt/hold without a complete result."""

    record: SpendRecord
