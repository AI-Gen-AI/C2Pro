"""JV1-A5: sweep behaviour for n4_only_pilot-marked documents, with a scripted session.

The PostgreSQL acceptance lives in tests/integration/document_flow; these cover the
same branches without a database so they run in the coverage jobs too.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from src.core.processing_authority import ProcessingStage
from src.core.tasks import document_recovery as dr
from src.documents.application.n4_only_ingestion_effects_guard import (
    BEFORE_EFFECTS,
    GUARD_KEY,
    MAY_HAVE_OCCURRED,
)

TENANT, DOC = uuid4(), uuid4()


class _Result:
    def __init__(self, value=None, rows=None):
        self._value, self._rows = value, rows or []

    def all(self):
        return self._rows

    def one_or_none(self):
        return self._value

    def scalar(self):
        return self._value


class _Session:
    def __init__(self, claim_row, *, ledger_present=True, history=False):
        self.claim_row, self.ledger_present, self.history = claim_row, ledger_present, history
        self.executed: list[tuple[str, dict]] = []

    async def execute(self, sql, params=None):
        text_ = str(sql)
        self.executed.append((text_, params or {}))
        if sql is dr._SCAN_SQL:
            return _Result(rows=[SimpleNamespace(id=DOC, tenant_id=TENANT)])
        if sql is dr._CLAIM_SQL:
            return _Result(self.claim_row)
        if sql is dr._N4_LEDGER_PRESENT_SQL:
            return _Result(self.ledger_present)
        if sql is dr._N4_HISTORY_SQL:
            return _Result(self.history)
        return _Result()

    async def rollback(self):
        return None


def _row(status: str, metadata: dict):
    return SimpleNamespace(
        id=DOC,
        tenant_id=TENANT,
        upload_status=status,
        document_type="contract",
        document_metadata=metadata,
        version=1,
        current_revision_id=uuid4(),
        hitl_pending=False,
    )


def _claimed(stage: ProcessingStage):
    return SimpleNamespace(stage=stage, generation=7, to_message=lambda: {"stage": stage.value, "generation": 7})


async def _run(monkeypatch, session, *, claimed=None, may_fail=True):
    @asynccontextmanager
    async def factory(_tenant):
        yield session

    monkeypatch.setattr(dr.processing_authority, "claim_for_recovery", AsyncMock(return_value=claimed))
    monkeypatch.setattr(dr.processing_authority, "recovery_may_fail", AsyncMock(return_value=may_fail))
    fail_unowned = AsyncMock()
    monkeypatch.setattr(dr.processing_authority, "fail_unowned", fail_unowned)
    ingestion, analysis, pilot = Mock(), Mock(), Mock()
    result = await dr._sweep_async(
        session_factory=factory,
        ingestion_task=ingestion,
        analysis_task=analysis,
        pilot_analysis_task=pilot,
    )
    return result, ingestion, analysis, pilot, fail_unowned


def _marker(**extra):
    return {"state": "QUEUED", **extra}


@pytest.mark.asyncio
async def test_before_effects_ingestion_is_requeued_with_generation(monkeypatch):
    session = _Session(_row("processing", {"n4_only_pilot": _marker(**{GUARD_KEY: {"state": BEFORE_EFFECTS}})}))
    result, ingestion, analysis, pilot, _ = await _run(
        monkeypatch, session, claimed=_claimed(ProcessingStage.INGESTION)
    )
    assert result["requeued_ingestion"] == 1 and result["pilot_recovered"] == 1
    kwargs = ingestion.apply_async.call_args.kwargs
    assert kwargs["queue"] == "document_ingestion"
    assert kwargs["kwargs"]["generation"] == 7
    analysis.apply_async.assert_not_called()
    pilot.apply_async.assert_not_called()


@pytest.mark.asyncio
async def test_may_have_effects_ingestion_fails_for_manual_review(monkeypatch):
    session = _Session(_row("processing", {"n4_only_pilot": _marker(**{GUARD_KEY: {"state": MAY_HAVE_OCCURRED}})}))
    result, ingestion, analysis, pilot, fail_unowned = await _run(monkeypatch, session)
    assert result["failed_retryable"] == 1 and result["pilot_manual_review"] == 1
    for task in (ingestion, analysis, pilot):
        task.apply_async.assert_not_called()
    mark = next(p for s, p in session.executed if "UPDATE documents" in s and "upload_status" in s)
    assert mark["error_message"] == dr.N4_MANUAL_REVIEW_MESSAGE
    assert '"reason":"n4_only_manual_review_required"' in mark["recovery"]
    fail_unowned.assert_awaited_once()


@pytest.mark.asyncio
async def test_manual_review_is_skipped_when_a_live_owner_exists(monkeypatch):
    session = _Session(_row("processing", {"n4_only_pilot": _marker()}))
    result, *_ = await _run(monkeypatch, session, may_fail=False)
    assert result["failed_retryable"] == 0 and result["skipped_race"] == 1


@pytest.mark.asyncio
async def test_exhausted_attempts_for_a_marked_document_need_manual_review(monkeypatch):
    metadata = {
        "n4_only_pilot": _marker(**{GUARD_KEY: {"state": BEFORE_EFFECTS}}),
        dr.RECOVERY_METADATA_KEY: {
            "stage": "processing",
            "generation": f"v1:{uuid4()}",
            "attempts": dr.MAX_RECOVERY_ATTEMPTS,
        },
    }
    row = _row("processing", metadata)
    metadata[dr.RECOVERY_METADATA_KEY]["generation"] = dr._generation(
        version=1, revision_id=row.current_revision_id
    )
    result, ingestion, *_ = await _run(monkeypatch, _Session(row))
    assert result["pilot_manual_review"] == 1
    ingestion.apply_async.assert_not_called()


@pytest.mark.asyncio
async def test_analysis_without_n4_history_goes_to_the_pilot_task(monkeypatch):
    session = _Session(_row("parsed_pending_analysis", {"n4_only_pilot": _marker()}))
    result, ingestion, analysis, pilot, _ = await _run(
        monkeypatch, session, claimed=_claimed(ProcessingStage.ANALYSIS)
    )
    assert result["requeued_analysis"] == 1 and result["pilot_recovered"] == 1
    kwargs = pilot.apply_async.call_args.kwargs
    assert kwargs["queue"] == "document_analysis"
    assert kwargs["kwargs"]["generation"] == 7
    analysis.apply_async.assert_not_called()
    ingestion.apply_async.assert_not_called()


@pytest.mark.asyncio
async def test_analysis_defaults_to_the_real_pilot_task_when_none_injected(monkeypatch):
    from src.core.tasks import ingestion_tasks

    pilot = Mock()
    monkeypatch.setattr(ingestion_tasks, "process_document_n4_only_pilot_async", pilot, raising=False)
    session = _Session(_row("parsed_pending_analysis", {"n4_only_pilot": _marker()}))

    @asynccontextmanager
    async def factory(_tenant):
        yield session

    monkeypatch.setattr(dr.processing_authority, "claim_for_recovery", AsyncMock(return_value=_claimed(ProcessingStage.ANALYSIS)))
    await dr._sweep_async(session_factory=factory, ingestion_task=Mock(), analysis_task=Mock())
    pilot.apply_async.assert_called_once()


@pytest.mark.asyncio
async def test_analysis_with_prior_n4_run_needs_manual_review(monkeypatch):
    session = _Session(_row("parsed_pending_analysis", {"n4_only_pilot": _marker()}), history=True)
    result, _, analysis, pilot, _ = await _run(monkeypatch, session)
    assert result["pilot_manual_review"] == 1
    analysis.apply_async.assert_not_called()
    pilot.apply_async.assert_not_called()


@pytest.mark.asyncio
async def test_missing_n4_ledger_fails_closed(monkeypatch):
    session = _Session(_row("parsed_pending_analysis", {"n4_only_pilot": _marker()}), ledger_present=False)
    result, _, _, pilot, _ = await _run(monkeypatch, session)
    assert result["pilot_manual_review"] == 1
    pilot.apply_async.assert_not_called()
    assert not any(s is dr._N4_HISTORY_SQL for s, _ in session.executed)


@pytest.mark.asyncio
async def test_unmarked_documents_still_use_the_generic_tasks(monkeypatch):
    session = _Session(_row("parsed_pending_analysis", {}))
    result, _, analysis, pilot, _ = await _run(
        monkeypatch, session, claimed=_claimed(ProcessingStage.ANALYSIS)
    )
    assert result["requeued_analysis"] == 1 and result["pilot_recovered"] == 0
    assert analysis.apply_async.call_args.kwargs["queue"] == "document_analysis"
    assert "generation" not in analysis.apply_async.call_args.kwargs["kwargs"]
    pilot.apply_async.assert_not_called()


@pytest.mark.asyncio
async def test_unmarked_ingestion_uses_the_ingestion_queue(monkeypatch):
    session = _Session(_row("processing", {}))
    result, ingestion, *_ = await _run(monkeypatch, session, claimed=_claimed(ProcessingStage.INGESTION))
    assert result["requeued_ingestion"] == 1
    assert ingestion.apply_async.call_args.kwargs["queue"] == "document_ingestion"
    assert "generation" not in ingestion.apply_async.call_args.kwargs["kwargs"]
