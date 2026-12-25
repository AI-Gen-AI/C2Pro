"""JV1-A3: a soft time limit leaves a visible, retryable state -- never PARSING."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from src.core.processing_authority import ProcessingAuthorityLost
from src.core.tasks import ingestion_tasks
from src.core.tasks.time_limits import (
    PROCESSING_TIME_LIMIT_CODE,
    PROCESSING_TIME_LIMIT_MESSAGE_ES,
    ProcessingTimeLimitExceeded,
    SoftTimeLimitExceeded,
    is_time_limit_error,
)
from src.documents.application.dtos import DocumentLifecycleStatus, document_lifecycle_status
from src.documents.domain.models import DocumentStatus


def test_message_is_spanish_and_invites_retry() -> None:
    assert PROCESSING_TIME_LIMIT_MESSAGE_ES == (
        "El procesamiento superó el tiempo máximo; puedes reintentarlo."
    )
    assert str(ProcessingTimeLimitExceeded()) == PROCESSING_TIME_LIMIT_MESSAGE_ES


def test_time_limit_errors_are_recognised() -> None:
    assert is_time_limit_error(SoftTimeLimitExceeded())
    assert is_time_limit_error(ProcessingTimeLimitExceeded())
    assert not is_time_limit_error(RuntimeError("boom"))


def test_retry_options_never_auto_retry_a_timeout() -> None:
    """Auto-retrying an analysis that burned its budget would bill N4 again."""
    excluded = ingestion_tasks.ANALYSIS_TASK_RETRY_OPTIONS["dont_autoretry_for"]
    assert SoftTimeLimitExceeded in excluded
    assert ProcessingTimeLimitExceeded in excluded


def _grant() -> object:
    return SimpleNamespace(document_id=uuid4())


def _self() -> SimpleNamespace:
    return SimpleNamespace(request=SimpleNamespace(id="task-1", retries=0))


def test_ingestion_signal_outside_the_coroutine_is_recorded_not_left_parsing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The signal can unwind the loop from outside _process; the wrapper records it."""
    document_id = uuid4()
    tenant_id = uuid4()
    runs: list[object] = []
    recorded = AsyncMock()

    def fake_run(awaitable):  # type: ignore[no-untyped-def]
        runs.append(awaitable)
        if len(runs) == 1:
            awaitable.close()
            # _process had claimed its grant before the signal arrived.
            ingestion_tasks._note_progress(tenant_id=tenant_id, grant=_grant())
            raise SoftTimeLimitExceeded(1500)
        return asyncio.run(awaitable)

    monkeypatch.setattr(ingestion_tasks, "run_async_db_task", fake_run)
    monkeypatch.setattr(ingestion_tasks, "_record_ingestion_time_limit", recorded)

    result = ingestion_tasks.process_document_async(_self(), document_id=str(document_id))

    assert result["status"] == "time_limit_exceeded"
    assert result["stage"] == "ingestion"
    assert result["message"] == PROCESSING_TIME_LIMIT_MESSAGE_ES
    recorded.assert_awaited_once()
    assert recorded.await_args.args[0] == document_id
    assert recorded.await_args.args[1].tenant_id == tenant_id


def test_ingestion_does_not_double_record_when_the_coroutine_already_did(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorded = AsyncMock()

    def fake_run(awaitable):  # type: ignore[no-untyped-def]
        awaitable.close()
        ingestion_tasks._note_progress(
            tenant_id=uuid4(), grant=_grant(), failure_recorded=True
        )
        raise ProcessingTimeLimitExceeded()

    monkeypatch.setattr(ingestion_tasks, "run_async_db_task", fake_run)
    monkeypatch.setattr(ingestion_tasks, "_record_ingestion_time_limit", recorded)

    result = ingestion_tasks.process_document_async(_self(), document_id=str(uuid4()))

    assert result["status"] == "time_limit_exceeded"
    assert result["recorded"] is True
    recorded.assert_not_awaited()


def test_ingestion_timeout_before_any_grant_writes_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No authority claimed yet => nothing to fence; the reconciler is the backstop."""
    recorded = AsyncMock()

    def fake_run(awaitable):  # type: ignore[no-untyped-def]
        awaitable.close()
        raise SoftTimeLimitExceeded(1500)

    monkeypatch.setattr(ingestion_tasks, "run_async_db_task", fake_run)
    monkeypatch.setattr(ingestion_tasks, "_record_ingestion_time_limit", recorded)

    result = ingestion_tasks.process_document_async(_self(), document_id=str(uuid4()))

    assert result["status"] == "time_limit_exceeded"
    assert result["recorded"] is False
    recorded.assert_not_awaited()


def test_ingestion_record_failure_does_not_mask_the_timeout_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runs: list[int] = []

    def fake_run(awaitable):  # type: ignore[no-untyped-def]
        runs.append(1)
        awaitable.close()
        if len(runs) == 1:
            ingestion_tasks._note_progress(tenant_id=uuid4(), grant=_grant())
            raise SoftTimeLimitExceeded(1500)
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(ingestion_tasks, "run_async_db_task", fake_run)

    result = ingestion_tasks.process_document_async(_self(), document_id=str(uuid4()))

    assert result["status"] == "time_limit_exceeded"
    assert result["recorded"] is False


def test_analysis_signal_outside_the_coroutine_is_recorded_and_not_retried(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id = uuid4()
    document_id = uuid4()
    outside = AsyncMock()

    async def interrupted(**_kwargs):  # type: ignore[no-untyped-def]
        ingestion_tasks._note_progress(tenant_id=tenant_id, grant=_grant())
        raise SoftTimeLimitExceeded(1200)

    def fake_run(awaitable):  # type: ignore[no-untyped-def]
        return asyncio.run(awaitable)

    monkeypatch.setattr(ingestion_tasks, "_run_document_analysis", interrupted)
    monkeypatch.setattr(ingestion_tasks, "_push_trigger_failure_to_dlq", AsyncMock())
    monkeypatch.setattr(
        ingestion_tasks, "_close_document_analysis_task_resources", AsyncMock()
    )
    monkeypatch.setattr(ingestion_tasks, "run_async_db_task", fake_run)
    monkeypatch.setattr(ingestion_tasks, "_record_analysis_time_limit_outside_task", outside)

    task = SimpleNamespace(request=SimpleNamespace(id="a-1", retries=0), retry=Mock())
    result = ingestion_tasks.process_document_analysis_async(
        task, tenant_id=str(tenant_id), document_id=str(document_id)
    )

    assert result["status"] == "time_limit_exceeded"
    assert result["stage"] == "analysis"
    assert result["message"] == PROCESSING_TIME_LIMIT_MESSAGE_ES
    task.retry.assert_not_called()
    outside.assert_awaited_once()
    assert outside.await_args.args[1] == document_id


def test_n4_pilot_timeout_is_recorded_too(monkeypatch: pytest.MonkeyPatch) -> None:
    outside = AsyncMock()

    async def interrupted(**_kwargs):  # type: ignore[no-untyped-def]
        ingestion_tasks._note_progress(tenant_id=uuid4(), grant=_grant())
        raise ProcessingTimeLimitExceeded()

    monkeypatch.setattr(ingestion_tasks, "_run_document_analysis", interrupted)
    monkeypatch.setattr(ingestion_tasks, "_push_trigger_failure_to_dlq", AsyncMock())
    monkeypatch.setattr(
        ingestion_tasks, "_close_document_analysis_task_resources", AsyncMock()
    )
    monkeypatch.setattr(ingestion_tasks, "run_async_db_task", lambda a: asyncio.run(a))
    monkeypatch.setattr(ingestion_tasks, "_record_analysis_time_limit_outside_task", outside)

    result = ingestion_tasks.process_document_n4_only_pilot_async(
        SimpleNamespace(request=SimpleNamespace(id="p-1", retries=0)),
        tenant_id=str(uuid4()),
        document_id=str(uuid4()),
        generation=3,
    )

    assert result["status"] == "time_limit_exceeded"
    outside.assert_awaited_once()


@pytest.mark.asyncio
async def test_analysis_record_writes_retryable_state_under_the_fence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id, document_id = uuid4(), uuid4()
    document = SimpleNamespace(document_metadata={"parsed_text": "x"})
    repo = SimpleNamespace(
        get_by_id=AsyncMock(return_value=document), update_metadata=AsyncMock()
    )
    session = SimpleNamespace(commit=AsyncMock(), rollback=AsyncMock())
    verify, settle = AsyncMock(), AsyncMock()
    monkeypatch.setattr(ingestion_tasks.processing_authority, "verify_in_transaction", verify)
    monkeypatch.setattr(ingestion_tasks.processing_authority, "settle", settle)
    grant = _grant()
    progress = ingestion_tasks._TaskProgress()
    token = ingestion_tasks._TASK_PROGRESS.set(progress)
    try:
        ok = await ingestion_tasks._record_analysis_time_limit(
            session, repo, tenant_id=tenant_id, document_id=document_id, grant=grant
        )
    finally:
        ingestion_tasks._TASK_PROGRESS.reset(token)

    assert ok is True
    assert progress.failure_recorded is True
    written = repo.update_metadata.await_args.args[2]
    assert written["analysis_last_attempt_incomplete"] is True
    assert written["analysis_failure_code"] == PROCESSING_TIME_LIMIT_CODE
    assert written["analysis_failure_message"] == PROCESSING_TIME_LIMIT_MESSAGE_ES
    assert written["parsed_text"] == "x"
    verify.assert_awaited_once()
    assert settle.await_args.kwargs["error"] == PROCESSING_TIME_LIMIT_MESSAGE_ES
    session.commit.assert_awaited_once()
    # The stored status + flag is what makes the lifecycle retryable in the UI.
    assert (
        document_lifecycle_status(
            DocumentStatus.PARSED_PENDING_ANALYSIS, analysis_attempt_failed=True
        )
        is DocumentLifecycleStatus.FAILED_RETRYABLE
    )


@pytest.mark.asyncio
async def test_analysis_record_writes_nothing_when_authority_was_lost(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = SimpleNamespace(
        get_by_id=AsyncMock(return_value=SimpleNamespace(document_metadata={})),
        update_metadata=AsyncMock(),
    )
    session = SimpleNamespace(commit=AsyncMock(), rollback=AsyncMock())
    monkeypatch.setattr(
        ingestion_tasks.processing_authority,
        "verify_in_transaction",
        AsyncMock(side_effect=ProcessingAuthorityLost("taken over")),
    )

    ok = await ingestion_tasks._record_analysis_time_limit(
        session, repo, tenant_id=uuid4(), document_id=uuid4(), grant=_grant()
    )

    assert ok is False
    repo.update_metadata.assert_not_awaited()
    session.commit.assert_not_awaited()
    session.rollback.assert_awaited_once()


# --- fresh-loop recording helpers -------------------------------------------------


def _patch_session(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    from contextlib import asynccontextmanager

    session = SimpleNamespace(commit=AsyncMock(), rollback=AsyncMock())

    @asynccontextmanager
    async def raw_session():
        yield session

    monkeypatch.setattr(ingestion_tasks, "get_raw_session", raw_session)
    monkeypatch.setattr(ingestion_tasks, "init_db", AsyncMock())
    monkeypatch.setattr(
        ingestion_tasks, "SqlAlchemyDocumentRepository", lambda session: SimpleNamespace()
    )
    return session


@pytest.mark.asyncio
async def test_record_ingestion_time_limit_uses_the_fenced_failure_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_session(monkeypatch)
    record = AsyncMock()
    monkeypatch.setattr(ingestion_tasks, "_record_ingestion_failure", record)
    progress = ingestion_tasks._TaskProgress(tenant_id=uuid4(), grant=_grant())

    await ingestion_tasks._record_ingestion_time_limit(uuid4(), progress)

    assert progress.failure_recorded is True
    assert isinstance(record.await_args.kwargs["error"], ProcessingTimeLimitExceeded)


@pytest.mark.asyncio
async def test_record_ingestion_time_limit_without_grant_is_a_noop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    record = AsyncMock()
    monkeypatch.setattr(ingestion_tasks, "_record_ingestion_failure", record)
    await ingestion_tasks._record_ingestion_time_limit(uuid4(), ingestion_tasks._TaskProgress())
    record.assert_not_awaited()


@pytest.mark.asyncio
async def test_record_ingestion_time_limit_lost_authority_writes_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _patch_session(monkeypatch)
    monkeypatch.setattr(
        ingestion_tasks,
        "_record_ingestion_failure",
        AsyncMock(side_effect=ProcessingAuthorityLost("taken over")),
    )
    progress = ingestion_tasks._TaskProgress(tenant_id=uuid4(), grant=_grant())

    await ingestion_tasks._record_ingestion_time_limit(uuid4(), progress)

    assert progress.failure_recorded is False
    session.rollback.assert_awaited_once()


@pytest.mark.asyncio
async def test_analysis_outside_task_records_and_pushes_dlq(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_session(monkeypatch)
    monkeypatch.setattr(
        ingestion_tasks, "_record_analysis_time_limit", AsyncMock(return_value=True)
    )
    dlq = AsyncMock()
    monkeypatch.setattr(ingestion_tasks, "_push_trigger_failure_to_dlq", dlq)
    progress = ingestion_tasks._TaskProgress(tenant_id=uuid4(), grant=_grant())

    await ingestion_tasks._record_analysis_time_limit_outside_task(uuid4(), uuid4(), progress)

    assert progress.failure_recorded is True
    dlq.assert_awaited_once()


@pytest.mark.asyncio
async def test_analysis_outside_task_survives_dlq_failure_and_missing_grant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_session(monkeypatch)
    monkeypatch.setattr(
        ingestion_tasks, "_record_analysis_time_limit", AsyncMock(return_value=False)
    )
    monkeypatch.setattr(
        ingestion_tasks, "_push_trigger_failure_to_dlq", AsyncMock(side_effect=RuntimeError("x"))
    )
    progress = ingestion_tasks._TaskProgress(tenant_id=uuid4(), grant=_grant())
    await ingestion_tasks._record_analysis_time_limit_outside_task(uuid4(), uuid4(), progress)
    assert progress.failure_recorded is False

    # No grant: nothing to fence, nothing written.
    await ingestion_tasks._record_analysis_time_limit_outside_task(
        uuid4(), uuid4(), ingestion_tasks._TaskProgress()
    )


@pytest.mark.asyncio
async def test_analysis_record_unexpected_error_rolls_back_and_reports_false(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = SimpleNamespace(get_by_id=AsyncMock(side_effect=RuntimeError("db down")))
    session = SimpleNamespace(commit=AsyncMock(), rollback=AsyncMock())

    ok = await ingestion_tasks._record_analysis_time_limit(
        session, repo, tenant_id=uuid4(), document_id=uuid4(), grant=_grant()
    )

    assert ok is False
    session.rollback.assert_awaited_once()


def test_finish_analysis_time_limit_swallows_recording_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def boom(awaitable):  # type: ignore[no-untyped-def]
        awaitable.close()
        raise RuntimeError("db down")

    monkeypatch.setattr(ingestion_tasks, "run_async_db_task", boom)
    monkeypatch.setattr(
        ingestion_tasks, "_record_analysis_time_limit_outside_task", AsyncMock()
    )
    progress = ingestion_tasks._TaskProgress(tenant_id=uuid4(), grant=_grant())

    result = ingestion_tasks._finish_analysis_time_limit(
        tenant_id=uuid4(), document_id=uuid4(), progress=progress
    )

    assert result["recorded"] is False


def test_note_progress_without_a_task_context_is_harmless() -> None:
    ingestion_tasks._note_progress(failure_recorded=True)


# --- document list surface --------------------------------------------------------


def test_status_detail_shows_the_persisted_timeout_message() -> None:
    from src.documents.adapters.http.router import (
        _analysis_failure_message,
        _document_status_detail,
    )

    doc = SimpleNamespace(
        document_metadata={"analysis_failure_message": PROCESSING_TIME_LIMIT_MESSAGE_ES}
    )
    failed = DocumentLifecycleStatus.FAILED_RETRYABLE
    assert _analysis_failure_message(doc, failed) == PROCESSING_TIME_LIMIT_MESSAGE_ES
    assert _analysis_failure_message(doc, DocumentLifecycleStatus.ANALYZED) is None
    assert _analysis_failure_message(SimpleNamespace(document_metadata=None), failed) is None
    assert (
        _document_status_detail(
            DocumentStatus.PARSED_PENDING_ANALYSIS, failed, None, None, PROCESSING_TIME_LIMIT_MESSAGE_ES
        )
        == PROCESSING_TIME_LIMIT_MESSAGE_ES
    )
    assert "did not complete" in _document_status_detail(
        DocumentStatus.PARSED_PENDING_ANALYSIS, failed, None
    )


# --- in-loop branch of _run_document_analysis -------------------------------------


@pytest.mark.parametrize("recorded", [True, False])
@pytest.mark.asyncio
async def test_run_document_analysis_translates_soft_limit_and_falls_back_to_release(
    monkeypatch: pytest.MonkeyPatch, recorded: bool
) -> None:
    from contextlib import asynccontextmanager

    from src.documents.domain.models import DocumentType

    session = SimpleNamespace(commit=AsyncMock(), rollback=AsyncMock())

    @asynccontextmanager
    async def raw_session():
        yield session

    document = SimpleNamespace(
        document_type=DocumentType.CONTRACT,
        upload_status=DocumentStatus.PARSED_PENDING_ANALYSIS,
        is_parsed=lambda: True,
        document_metadata={},
    )

    async def idle_heartbeat(**_kwargs):  # type: ignore[no-untyped-def]
        await asyncio.sleep(3600)

    async def interrupted(**_kwargs):  # type: ignore[no-untyped-def]
        raise SoftTimeLimitExceeded(1200)

    monkeypatch.setattr(ingestion_tasks, "get_raw_session", raw_session)
    monkeypatch.setattr(ingestion_tasks, "init_db", AsyncMock())
    monkeypatch.setattr(
        ingestion_tasks,
        "SqlAlchemyDocumentRepository",
        lambda session: SimpleNamespace(get_by_id=AsyncMock(return_value=document)),
    )
    monkeypatch.setattr(
        ingestion_tasks, "_claim_processing", AsyncMock(return_value=(_grant(), "acquired"))
    )
    monkeypatch.setattr(ingestion_tasks, "_document_processing_heartbeat_loop", idle_heartbeat)
    monkeypatch.setattr(ingestion_tasks, "_analyze_owned", interrupted)
    record = AsyncMock(return_value=recorded)
    release = AsyncMock()
    monkeypatch.setattr(ingestion_tasks, "_record_analysis_time_limit", record)
    monkeypatch.setattr(ingestion_tasks, "_release_analysis_after_failure", release)

    with pytest.raises(ProcessingTimeLimitExceeded):
        await ingestion_tasks._run_document_analysis(tenant_id=uuid4(), document_id=uuid4())

    record.assert_awaited_once()
    assert release.await_count == (0 if recorded else 1)
