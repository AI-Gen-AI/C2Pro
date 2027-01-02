"""WP1's actual PostgreSQL ledger adapter; synthetic text and zero network.

Uses the same upgraded disposable *_test DB as the existing N4 PG suites.
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from decimal import Decimal
from hashlib import sha256
from uuid import uuid4

import asyncpg
import pytest
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from src.core.ai.review.contracts import (
    OutputTruncated,
    ProviderOutcomeUnknown,
    ProviderUsageObservation,
    ReviewReceipt,
    ReviewResult,
    ReviewRoute,
    ReviewTask,
)
from src.core.ai.review.n4_spend_ledger import N4SpendLedger
from src.core.ai.review.service import ReviewService
from src.core.ai.review.spend import (
    N4Findings,
    ReplayedReview,
    ReviewBudgetExceeded,
    ReviewReconciliation,
)
from tests.integration.analysis.test_n4_incremental_store_pg import (
    _DSN,
    _db_period,
    _new_authority,
    _seed_caps,
    _seed_identity,
)

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(not _DSN, reason="requires disposable upgraded *_test PostgreSQL (C2PRO_N4_SCRATCH_DSN)"),
]
_SOURCE = "Synthetic contractor obligation for unit and ledger verification."


class Output(BaseModel):
    answer: str


def _mapping(output):
    return N4Findings(({
        "finding_key": sha256(output.answer.encode()).hexdigest(),
        "source_refs": [{"start": 0, "end": 9}],
        "claim": {"answer": output.answer},
    },))


@asynccontextmanager
async def _setup(cap="1.000000"):
    authority = _new_authority(uuid4(), uuid4(), uuid4())
    project = uuid4()
    conn = await asyncpg.connect(_DSN)
    try:
        await _seed_identity(conn, authority=authority, project=project)
        await _seed_caps(conn, authority.tenant_id, project, authority.document_id, cap)
    finally:
        await conn.close()
    engine = create_async_engine(_DSN.replace("postgresql://", "postgresql+asyncpg://", 1))
    try:
        ledger = N4SpendLedger(
            lambda: AsyncSession(engine), authority,
            model_safe_text=_SOURCE, period_key=_db_period(),
        )
        run_id = await ledger.create_global_run(
            model_safe_text=_SOURCE, project_id=project, config_sha256="b" * 64,
            budget_cap_usd=Decimal(cap),
        )
        # No live route: deliberately synthetic test prices.
        route = ReviewRoute(
            "openai", "gpt-4.1-2025-04-14", 100_000, 128, Decimal("2"), Decimal("8"),
        )
        task = ReviewTask(run_id, authority.document_id, "n4", route.model, "wp1-test")
        yield ledger, task, route, engine
    finally:
        await engine.dispose()


class MockProvider:
    def __init__(self, ledger, task, route, finishes):
        self.ledger = ledger
        self.task = task
        self.route = route
        self.finishes = list(finishes)
        self.calls = []

    async def count_tokens(self, **_kwargs):
        return 40

    async def review(self, **kwargs):
        self.calls.append(kwargs["max_output_tokens"])
        attempt = len(self.calls)
        # A separate committed transaction must see the held reservation.
        record = await self.ledger.lookup(self.task, attempt)
        assert record is not None and record.status == "RESERVED"
        finish = self.finishes.pop(0)
        if finish == "unknown":
            raise ProviderOutcomeUnknown(ProviderUsageObservation(
                "openai", "unverified-model", 40, 10, "synthetic-receipt",
            ))
        receipt = ReviewReceipt(
            "openai", self.route.model, 40, 10, self.route.charge(40, 10), finish, 1,
        )
        if finish == "length":
            raise OutputTruncated(receipt)
        return ReviewResult(Output(answer="ok"), receipt)


def _args(task):
    return {
        "task": task, "system_prompt": "Synthetic", "user_prompt": _SOURCE,
        "output_schema": Output, "max_output_tokens": 32, "map_findings": _mapping,
    }


async def _receipt_totals(engine, ledger, task):
    async with AsyncSession(engine) as session, session.begin():
        await session.execute(text("SELECT set_config('app.current_tenant', :tenant, true)"),
                              {"tenant": str(ledger.authority.tenant_id)})
        row = (await session.execute(text("""
            SELECT count(*) AS attempts, sum(spent_usd) AS spent,
                   count(*) FILTER (WHERE status IN ('RESERVED','UNKNOWN')) AS open
              FROM public.n4_usage_reservations
             WHERE tenant_id=CAST(:tenant AS uuid) AND run_id=CAST(:run AS uuid)
        """), {"tenant": str(ledger.authority.tenant_id), "run": str(task.run_id)})).mappings().one()
        return dict(row)


async def test_wp1_full_window_atomic_replay_real_postgres():
    async with _setup() as (ledger, task, route, engine):
        provider = MockProvider(ledger, task, route, ["stop"])
        service = ReviewService(provider, ledger)
        # Two simultaneous callers use one durable reservation.
        results = await asyncio.gather(service.execute(**_args(task)), service.execute(**_args(task)))
        assert any(isinstance(result, ReviewResult) for result in results)
        replay = await service.execute(**_args(task))
        assert isinstance(replay, ReplayedReview)
        assert replay.record.findings == _mapping(Output(answer="ok"))
        assert provider.calls == [32]
        assert await _receipt_totals(engine, ledger, task) == {
            "attempts": 1, "spent": route.charge(40, 10), "open": 0,
        }
        async with AsyncSession(engine) as session, session.begin():
            await session.execute(text("SELECT set_config('app.current_tenant', :tenant, true)"),
                                  {"tenant": str(ledger.authority.tenant_id)})
            row = (await session.execute(text("""
                SELECT ordinal, core_start, core_end, context_sha256, status
                  FROM public.n4_extraction_windows
                 WHERE tenant_id=CAST(:tenant AS uuid) AND run_id=CAST(:run AS uuid)
            """), {"tenant": str(ledger.authority.tenant_id),
                   "run": str(task.run_id)})).one()
            assert tuple(row) == (0, 0, len(_SOURCE), sha256(_SOURCE.encode()).hexdigest(), "EXAMINED")


async def test_wp1_retry_two_settled_receipts_real_postgres():
    async with _setup() as (ledger, task, route, engine):
        provider = MockProvider(ledger, task, route, ["length", "stop"])
        service = ReviewService(provider, ledger)
        result = await service.execute(**_args(task))
        assert isinstance(result, ReviewResult)
        replay = await service.execute(**_args(task))
        assert isinstance(replay, ReplayedReview) and replay.record.key == task.key(2)
        assert provider.calls == [32, 64]
        assert await _receipt_totals(engine, ledger, task) == {
            "attempts": 2, "spent": 2 * route.charge(40, 10), "open": 0,
        }


async def test_wp1_unknown_reconciliation_real_postgres():
    async with _setup() as (ledger, task, route, engine):
        provider = MockProvider(ledger, task, route, ["unknown"])
        service = ReviewService(provider, ledger)
        first = await service.execute(**_args(task))
        assert isinstance(first, ReviewReconciliation)
        assert first.record.status == "UNKNOWN"
        assert first.record.observed_usage == ProviderUsageObservation(
            "openai", "unverified-model", 40, 10, "synthetic-receipt",
        )
        assert first.record.spent_usd is None
        assert await service.execute(**_args(task)) == first
        assert provider.calls == [32]
        assert await _receipt_totals(engine, ledger, task) == {
            "attempts": 1, "spent": None, "open": 1,
        }
        reconciled = await ledger.reconcile_unknown(
            task, 1, actual_provider="openai", reason="synthetic test pessimistic settlement",
        )
        assert reconciled.status == "SETTLED"
        assert reconciled.spent_usd == first.record.reserved_usd
        assert reconciled.blocked_reason != "MODEL_UNVERIFIED"
        assert reconciled.observed_usage == first.record.observed_usage
        replay = await service.execute(**_args(task))
        assert isinstance(replay, ReviewReconciliation)
        assert replay.record == reconciled and provider.calls == [32]


async def test_wp1_no_credit_no_generation_real_postgres():
    async with _setup("0.000100") as (ledger, task, route, engine):
        provider = MockProvider(ledger, task, route, ["stop"])
        service = ReviewService(provider, ledger)
        with pytest.raises(ReviewBudgetExceeded):
            await service.execute(**_args(task))
        assert provider.calls == []
        assert await _receipt_totals(engine, ledger, task) == {
            "attempts": 0, "spent": None, "open": 0,
        }


async def test_wp1_cancelled_invocation_keeps_unknown_real_postgres():
    async with _setup() as (ledger, task, route, engine):
        entered = asyncio.Event()
        release = asyncio.Event()

        class PausedProvider(MockProvider):
            async def review(self, **kwargs):
                self.calls.append(kwargs["max_output_tokens"])
                record = await ledger.lookup(task, 1)
                assert record is not None and record.status == "RESERVED"
                entered.set()
                await release.wait()

        provider = PausedProvider(ledger, task, route, [])
        service = ReviewService(provider, ledger)
        job = asyncio.create_task(service.execute(**_args(task)))
        await asyncio.wait_for(entered.wait(), 10)
        job.cancel()
        with pytest.raises(asyncio.CancelledError):
            await job
        record = await ledger.lookup(task, 1)
        assert record is not None and record.status == "UNKNOWN"
        assert record.spent_usd is None and record.findings is None
        replay = await service.execute(**_args(task))
        assert isinstance(replay, ReviewReconciliation) and replay.record == record
        assert provider.calls == [32]
        assert await _receipt_totals(engine, ledger, task) == {
            "attempts": 1, "spent": None, "open": 1,
        }
        reconciled = await ledger.reconcile_unknown(
            task, 1, actual_provider="openai", reason="synthetic recovery",
        )
        assert reconciled.status == "SETTLED"
        assert reconciled.spent_usd == record.reserved_usd
        assert reconciled.blocked_reason == "MODEL_UNVERIFIED"
        assert reconciled.observed_usage is None
        replay = await service.execute(**_args(task))
        assert isinstance(replay, ReviewReconciliation) and replay.record == reconciled
        assert provider.calls == [32]


async def test_wp1_reconcile_orphan_requires_explicit_stopped_confirmation():
    from src.analysis.adapters.persistence.n4_incremental_store import N4LedgerError

    async with _setup() as (ledger, task, route, engine):
        hold = await ledger.reserve(task, 1, route.reserve(40, 32))
        assert hold.record.status == "RESERVED"
        with pytest.raises(N4LedgerError, match="operator must verify"):
            await ledger.reconcile_unknown(task, 1, actual_provider="openai", reason="synthetic recovery")
        record = await ledger.lookup(task, 1)
        assert record is not None and record.status == "RESERVED"
        closed = await ledger.reconcile_unknown(
            task, 1, actual_provider="openai", reason="synthetic recovery",
            confirmed_attempt_stopped=True,
        )
        assert closed.status == "SETTLED" and closed.spent_usd == hold.record.reserved_usd
        assert closed.findings is None
        assert closed.blocked_reason == "MODEL_UNVERIFIED"
        assert closed.observed_usage is None
        assert await ledger.lookup(task, 1) == closed
        assert await _receipt_totals(engine, ledger, task) == {
            "attempts": 1, "spent": hold.record.reserved_usd, "open": 0,
        }
