"""WP1 recovery guard tests with transaction and store doubles, never a live DB."""
from dataclasses import replace
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from src.core.ai.review import n4_spend_ledger as adapter
from src.core.ai.review.contracts import ProviderUsageObservation, ReviewTask
from src.core.ai.review.spend import SpendRecord

pytestmark = pytest.mark.unit


@pytest.fixture
def scenario(monkeypatch):
    authority = SimpleNamespace(tenant_id=uuid4(), document_id=uuid4(), revision_id=uuid4())
    session = MagicMock()
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=False)
    tx = session.begin.return_value
    tx.__aenter__ = AsyncMock(return_value=tx)
    tx.__aexit__ = AsyncMock(return_value=False)
    ledger = adapter.N4SpendLedger(
        lambda: session, authority, model_safe_text="synthetic", period_key="2026-12",
    )
    task = ReviewTask(uuid4(), authority.document_id, "n4", "synthetic-model", "v1")
    record = SpendRecord(uuid4(), task.key(), "UNKNOWN", Decimal("0.001"))
    monkeypatch.setattr(ledger, "_context", AsyncMock())
    monkeypatch.setattr(ledger, "_validate_run", AsyncMock())
    monkeypatch.setattr(adapter, "account_call", AsyncMock(return_value="UNKNOWN"))
    monkeypatch.setattr(adapter, "block_window", AsyncMock())
    monkeypatch.setattr(adapter, "settle_unknown_pessimistically", AsyncMock(return_value=record.reserved_usd))
    return ledger, session, task, record


def _mock_lookup(monkeypatch, ledger, *records):
    mocked = AsyncMock(side_effect=records)
    monkeypatch.setattr(ledger, "_lookup", mocked)
    return mocked


@pytest.mark.asyncio
async def test_reconcile_without_usage_marks_durable_gap_and_run_report(scenario, monkeypatch, caplog):
    ledger, session, task, record = scenario
    closed = replace(record, status="SETTLED", spent_usd=record.reserved_usd,
                     blocked_reason=adapter.MODEL_UNVERIFIED)
    _mock_lookup(monkeypatch, ledger, record, closed)
    assert await ledger.reconcile_unknown(
        task, 1, actual_provider="openai", reason="synthetic operator decision",
    ) == closed
    adapter.settle_unknown_pessimistically.assert_awaited_once_with(
        session, authority=ledger.authority, reservation_id=record.reservation_id,
        actual_provider="openai", reason="MODEL_UNVERIFIED: synthetic operator decision",
    )
    adapter.block_window.assert_awaited_once_with(
        session, authority=ledger.authority, run_id=task.run_id,
        window_ordinal=0, reason=adapter.MODEL_UNVERIFIED,
    )
    event = next(r for r in caplog.records if r.message == "review_run_pessimistic_reconciliation")
    assert event.run_id == str(task.run_id)
    assert event.model_identity_status == adapter.MODEL_UNVERIFIED
    assert event.idempotency_key == task.key()
    assert event.settled_cost_usd == str(record.reserved_usd)
    assert not hasattr(event, "observed_model")


@pytest.mark.asyncio
@pytest.mark.parametrize("with_usage", [False, True])
async def test_lookup_does_not_invent_observation_or_erase_earlier_verified_receipt(scenario, with_usage):
    ledger, session, task, record = scenario
    row = {
        "reservation_id": record.reservation_id, "status": "SETTLED",
        "reserved_usd": record.reserved_usd, "spent_usd": record.reserved_usd,
        "model_name": task.model, "actual_model_name": task.model, "actual_provider": "openai",
        "input_tokens": 40 if with_usage else None, "output_tokens": 10 if with_usage else None,
        "provider_request_id": "verified-receipt" if with_usage else None,
        "window_status": "BLOCKED", "findings_sha256": None, "unresolved_refs": [],
        "blocked_reason": adapter.MODEL_UNVERIFIED,
    }
    result = MagicMock()
    result.mappings.return_value.one_or_none.return_value = row
    session.execute = AsyncMock(return_value=result)
    replay = await ledger._lookup(session, task, 1)
    assert replay.blocked_reason == adapter.MODEL_UNVERIFIED
    assert replay.spent_usd == record.reserved_usd
    expected = ProviderUsageObservation("openai", task.model, 40, 10, "verified-receipt") if with_usage else None
    assert replay.observed_usage == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["missing", "closed", "reserved", "changed", "partial", "blank", "missing_after"])
async def test_reconciliation_failure_branches(scenario, monkeypatch, case):
    ledger, _session, task, record = scenario
    confirmed = False
    reason = "synthetic reason"
    if case == "missing":
        rows, match = (None,), "no UNKNOWN"
    elif case == "closed":
        rows, match = (replace(record, status="SETTLED"),), "no UNKNOWN"
    elif case == "reserved":
        rows, match = (replace(record, status="RESERVED"),), "operator must verify"
    elif case == "changed":
        rows, match = (replace(record, status="RESERVED"),), "changed during orphan"
        confirmed = True
        adapter.account_call.return_value = "SETTLED"
    elif case == "partial":
        rows = (replace(record, observed_usage=ProviderUsageObservation("openai", None, 40, 10)),)
        match = "model identity requires"
    elif case == "blank":
        rows, match, reason = (record,), "bounded operator reason", "  "
    else:
        rows, match = (record, None), "reconciled reservation missing"
    _mock_lookup(monkeypatch, ledger, *rows)
    with pytest.raises(ValueError if case == "blank" else adapter.N4LedgerError, match=match):
        await ledger.reconcile_unknown(
            task, 1, actual_provider="openai", reason=reason,
            confirmed_attempt_stopped=confirmed,
        )
    if case != "missing_after":
        adapter.settle_unknown_pessimistically.assert_not_awaited()


@pytest.mark.asyncio
async def test_known_observed_identity_does_not_get_unverified_marker(scenario, monkeypatch):
    ledger, session, task, record = scenario
    record = replace(record, observed_usage=ProviderUsageObservation("openai", "observed-model", 40, 10))
    closed = replace(record, status="SETTLED", spent_usd=record.reserved_usd)
    _mock_lookup(monkeypatch, ledger, record, closed)
    assert await ledger.reconcile_unknown(task, 1, actual_provider="openai", reason="synthetic") == closed
    adapter.settle_unknown_pessimistically.assert_awaited_once_with(
        session, authority=ledger.authority, reservation_id=record.reservation_id,
        actual_provider="openai", reason="synthetic",
    )
    adapter.block_window.assert_not_awaited()
