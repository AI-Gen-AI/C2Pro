"""JV1-A3 -- real PostgreSQL acceptance.

A soft time limit in ingestion or analysis leaves a user-visible, retryable
state (never PARSING), recorded through the same fenced path as any other
failure, and never overwrites a newer owner.
"""
from __future__ import annotations

from contextlib import asynccontextmanager

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.core import processing_authority as pa
from src.core.processing_authority import ProcessingStage
from src.core.tasks import ingestion_tasks
from src.core.tasks.time_limits import (
    PROCESSING_TIME_LIMIT_CODE,
    PROCESSING_TIME_LIMIT_MESSAGE_ES,
    ProcessingTimeLimitExceeded,
    SoftTimeLimitExceeded,
)
from src.documents.application.dtos import DocumentLifecycleStatus, document_lifecycle_status
from src.documents.domain.models import DocumentStatus
from tests.integration.document_flow.test_711_processing_attempt_fence import (  # noqa: F401
    _recovery_index_trigger,
    _upload,
    worker,
)

pytestmark = pytest.mark.asyncio


async def _document_row(db: AsyncSession, document_id):
    await db.rollback()
    return (
        await db.execute(
            text(
                "SELECT upload_status::text AS status, parsing_error, document_metadata "
                "FROM documents WHERE id = :d"
            ),
            {"d": document_id},
        )
    ).one()


async def _operation(db: AsyncSession, document_id):
    return (
        await db.execute(
            text("SELECT * FROM document_processing_operations WHERE document_id = :d"),
            {"d": document_id},
        )
    ).first()


# ── A3: soft time limit -> visible, retryable state ──────────────────────────


async def test_ingestion_soft_limit_in_the_coroutine_leaves_error_not_parsing(
    db: AsyncSession, test_user, worker, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    document, revision = await _upload(db, worker, test_user)

    async def parser_hits_the_limit(_document, _path):
        raise SoftTimeLimitExceeded(1500)

    monkeypatch.setattr(ingestion_tasks.file_parser, "parse_document_file", parser_hits_the_limit)
    progress = ingestion_tasks._TaskProgress()
    token = ingestion_tasks._TASK_PROGRESS.set(progress)
    try:
        with pytest.raises(ProcessingTimeLimitExceeded):
            await ingestion_tasks._process(document.id, revision.revision_id)
    finally:
        ingestion_tasks._TASK_PROGRESS.reset(token)

    row = await _document_row(db, document.id)
    assert row.status == "error"  # never left in PARSING
    assert row.parsing_error == PROCESSING_TIME_LIMIT_MESSAGE_ES
    assert progress.failure_recorded is True
    op = await _operation(db, document.id)
    assert op.phase == "PENDING"  # lease released: a retry can acquire a new fence
    # ERROR is a retryable lifecycle state in the UI.
    assert (
        document_lifecycle_status(DocumentStatus.ERROR) is DocumentLifecycleStatus.ERROR
    )


async def test_ingestion_signal_outside_the_coroutine_is_recorded_through_the_fence(
    db: AsyncSession, test_user, worker, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    document, _revision = await _upload(db, worker, test_user)
    await db.execute(
        text("UPDATE documents SET upload_status = 'processing' WHERE id = :d"), {"d": document.id}
    )
    await db.commit()

    @asynccontextmanager
    async def raw_session():
        yield db

    async def no_init() -> None:
        return None

    monkeypatch.setattr(ingestion_tasks, "get_raw_session", raw_session)
    monkeypatch.setattr(ingestion_tasks, "init_db", no_init)
    acquired = await pa.acquire(
        db, tenant_id=test_user.tenant_id, document_id=document.id, stage=ProcessingStage.INGESTION
    )
    await db.commit()
    progress = ingestion_tasks._TaskProgress(
        tenant_id=test_user.tenant_id, grant=acquired.authority, source_revision=None
    )

    await ingestion_tasks._record_ingestion_time_limit(document.id, progress)

    row = await _document_row(db, document.id)
    assert row.status == "error"
    assert row.parsing_error == PROCESSING_TIME_LIMIT_MESSAGE_ES
    assert progress.failure_recorded is True


async def test_ingestion_timeout_never_overwrites_a_newer_owner(
    db: AsyncSession, test_user, worker, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    """If the lease was taken over meanwhile, the stale worker records nothing."""
    document, _revision = await _upload(db, worker, test_user)
    await db.execute(
        text("UPDATE documents SET upload_status = 'processing' WHERE id = :d"), {"d": document.id}
    )
    await db.commit()

    @asynccontextmanager
    async def raw_session():
        yield db

    async def no_init() -> None:
        return None

    monkeypatch.setattr(ingestion_tasks, "get_raw_session", raw_session)
    monkeypatch.setattr(ingestion_tasks, "init_db", no_init)
    first = await pa.acquire(
        db, tenant_id=test_user.tenant_id, document_id=document.id, stage=ProcessingStage.INGESTION
    )
    await db.commit()
    # Someone else now owns the stage: bump the fence.
    await db.execute(
        text(
            "UPDATE document_processing_operations SET fencing_token = fencing_token + 1 "
            "WHERE document_id = :d"
        ),
        {"d": document.id},
    )
    await db.commit()
    progress = ingestion_tasks._TaskProgress(
        tenant_id=test_user.tenant_id, grant=first.authority, source_revision=None
    )

    await ingestion_tasks._record_ingestion_time_limit(document.id, progress)

    row = await _document_row(db, document.id)
    assert row.status == "processing"
    assert row.parsing_error is None
    assert progress.failure_recorded is False


async def test_analysis_soft_limit_leaves_failed_retryable_with_spanish_message(
    db: AsyncSession, test_user, worker, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    document, _revision = await _upload(db, worker, test_user)
    await db.execute(
        text(
            "UPDATE documents SET upload_status = 'parsed_pending_analysis', "
            "document_metadata = CAST(:m AS jsonb) WHERE id = :d"
        ),
        {"m": '{"parsed_text": "Clause 1 the contractor shall deliver."}', "d": document.id},
    )
    await db.commit()

    async def graph_hits_the_limit(**_kwargs):
        raise SoftTimeLimitExceeded(1200)

    monkeypatch.setattr(ingestion_tasks, "_run_analysis_graph_best_effort", graph_hits_the_limit)
    progress = ingestion_tasks._TaskProgress()
    token = ingestion_tasks._TASK_PROGRESS.set(progress)
    try:
        with pytest.raises(ProcessingTimeLimitExceeded):
            await ingestion_tasks._run_document_analysis(
                tenant_id=test_user.tenant_id, document_id=document.id
            )
    finally:
        ingestion_tasks._TASK_PROGRESS.reset(token)

    row = await _document_row(db, document.id)
    assert row.status == "parsed_pending_analysis"
    metadata = row.document_metadata
    assert metadata["analysis_last_attempt_incomplete"] is True
    assert metadata["analysis_failure_code"] == PROCESSING_TIME_LIMIT_CODE
    assert metadata["analysis_failure_message"] == PROCESSING_TIME_LIMIT_MESSAGE_ES
    assert (
        document_lifecycle_status(
            DocumentStatus.PARSED_PENDING_ANALYSIS,
            analysis_attempt_failed=metadata["analysis_last_attempt_incomplete"],
        )
        is DocumentLifecycleStatus.FAILED_RETRYABLE
    )
    op = await _operation(db, document.id)
    assert op.phase == "PENDING"
    assert progress.failure_recorded is True


