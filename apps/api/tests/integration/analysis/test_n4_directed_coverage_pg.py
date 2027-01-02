"""Long synthetic contract, real ledger, simulated provider (no paid calls)."""
from __future__ import annotations

import re
from decimal import Decimal
from hashlib import sha256
from uuid import uuid4

import asyncpg
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.analysis.adapters.graph.n4_governed_bridge import assess_n4_run
from src.analysis.application.n4_global_review import (
    ReviewEvidenceContext,
    parse_review_profile,
    physical_pages,
    run_global_review,
)
from src.analysis.domain.n4_failure_kinds import N4CoverageStatus
from src.core.ai.review.contracts import ReviewReceipt, ReviewResult
from src.core.ai.review.n4_spend_ledger import N4SpendLedger
from src.documents.domain.quote_page_locator import PageSpan
from tests.integration.analysis.test_n4_incremental_store_pg import (
    _DSN,
    _db_period,
    _new_authority,
    _seed_caps,
    _seed_identity,
)
from tests.unit.analysis.test_n4_global_review import _finding, _output, _quote, _settings

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(not _DSN, reason="requires disposable migrated *_test PostgreSQL (C2PRO_N4_SCRATCH_DSN)"),
]


def _contract():
    bodies = [
        f"Section {n} Synthetic\nUNIQUE_PAGE_{n:03} contractor obligation.\n"
        + (f"Synthetic obligation number {n}. " * 25)
        for n in range(1, 75)
    ]
    spans = []
    offset = 0
    for page, body in enumerate(bodies, 1):
        spans.append(PageSpan(page, offset, offset + len(body)))
        offset += len(body)
    source = "".join(bodies)
    return source, physical_pages(source, spans, 74)


class Provider:
    route = _settings().route

    def __init__(self, mode):
        self.mode = mode
        self.calls = []

    async def count_tokens(self, **kwargs):
        return 40

    async def review(self, **kwargs):
        user = kwargs["user_prompt"]
        target = {int(n) for n in re.findall(r"UNIQUE_PAGE_(\d+)", user)}
        self.calls.append(target)
        if len(self.calls) == 1:
            assert target == set(range(1, 75))
            ranges = [(1, 39), (41, 69), (71, 74)] if self.mode == "partial" else [(1, 39), (41, 74)]
            finding_page = 2
            examined = False
        elif len(self.calls) == 2:
            assert target == ({40, 70} if self.mode == "partial" else {40})
            assert "ÍNDICE" in user and "P2: Section 2 Synthetic" in user
            ranges = [(40, 40)]
            finding_page = 40
            examined = self.mode != "partial"
        else:
            assert len(self.calls) == 3 and self.mode == "partial" and target == {70}
            ranges, finding_page, examined = [], None, False
        output = _output(
            [_finding("RIESGO", quotes=[_quote(
                f"UNIQUE_PAGE_{finding_page:03} contractor obligation.", finding_page,
            )])] if finding_page else [],
            examined=examined,
        ).model_copy(update={
            "examined_page_ranges": [
                type(_output([]).examined_page_ranges[0])(page_start=start, page_end=end)
                for start, end in ranges
            ],
        })
        return ReviewResult(output, ReviewReceipt(
            "openai", self.route.model, 40, 10, self.route.charge(40, 10), "stop", 1,
        ))


@pytest.mark.parametrize("mode,expected_calls", [("recovered", 2), ("partial", 3), ("budget", 1)])
async def test_long_contract_directed_recovery_and_durable_partial(mode, expected_calls):
    source, pages = _contract()
    assert len(source) > 50_000
    authority = _new_authority(uuid4(), uuid4(), uuid4())
    project = uuid4()
    run_cap = Decimal("0.000850") if mode == "budget" else Decimal("1")
    conn = await asyncpg.connect(_DSN)
    try:
        await _seed_identity(conn, authority=authority, project=project)
        await _seed_caps(conn, authority.tenant_id, project, authority.document_id, str(run_cap))
    finally:
        await conn.close()
    engine = create_async_engine(_DSN.replace("postgresql://", "postgresql+asyncpg://", 1))
    try:
        sessions = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        call_cap = Decimal("1")
        ledger = N4SpendLedger(sessions, authority, model_safe_text=source,
                               period_key=_db_period(), per_call_cap_usd=call_cap)
        provider = Provider(mode)
        playbook = parse_review_profile(None)
        args = {"ledger": ledger, "provider": provider, "settings": _settings(), "playbook": playbook,
                    "project_id": project, "source": source, "pages": pages,
                    "original": ReviewEvidenceContext(source, pages, [], lambda start, end: (start, end)),
                    "run_cap": run_cap, "call_cap": call_cap}
        run = await run_global_review(**args)
        assert len(provider.calls) == expected_calls
        assert run.open_reservations == 0
        assert run.settled_cost_usd == expected_calls * provider.route.charge(40, 10)
        assert run.settled_cost_usd <= run_cap
        assert run.diagnostics is not None
        assert run.diagnostics.accepted == (1 if mode == "budget" else 2)
        snapshot = run.result_snapshot(playbook=playbook, source_sha256=sha256(source.encode()).hexdigest())
        assert snapshot is not None
        assert snapshot["diagnostics"]["page_count"] == 74
        missing = [row for row in snapshot["diagnostics"]["section_coverage"] if row["status"] == "NOT_EXAMINED"]
        if mode == "recovered":
            assert run.outcome.status == "COMPLETE" and snapshot["complete"] is True
            assert missing == []
        else:
            assert run.outcome.status == "PARTIAL" and snapshot["complete"] is False
            assert run.outcome.coverage_status == N4CoverageStatus.COMPLETE_WITH_GAPS
            page = 70 if mode == "partial" else 40
            assert missing == [{"page_start": page, "page_end": page, "status": "NOT_EXAMINED"}]
            assert all(status == "NOT_EXAMINED" for _, status in run.diagnostics.control_coverage)
        # Re-read the actual persisted window/receipts using the bridge's interface.
        async with sessions() as session, session.begin():
            await ledger._context(session)
            windows = (await session.execute(text("""
                SELECT * FROM public.n4_extraction_windows WHERE run_id = :run
            """), {"run": run.outcome.run_id})).mappings().all()
            reservations = (await session.execute(text("""
                SELECT * FROM public.n4_usage_reservations WHERE run_id = :run
            """), {"run": run.outcome.run_id})).mappings().all()
            assert len(reservations) == expected_calls
            assert all(row["status"] == "SETTLED" for row in reservations)
            assert all(row["reserved_usd"] <= call_cap for row in reservations)
        coverage = assess_n4_run(
            outcome=run.outcome, windows=windows, reservations=reservations,
            source_sha256=sha256(source.encode()).hexdigest(),
            global_review_snapshot=snapshot,
        )
        assert coverage["status"] == ("COMPLETE" if mode == "recovered" else "COMPLETE_WITH_GAPS")
        replay = await run_global_review(**args)
        assert len(provider.calls) == expected_calls
        assert replay.diagnostics == run.diagnostics
        assert replay.settled_cost_usd == run.settled_cost_usd
    finally:
        await engine.dispose()
