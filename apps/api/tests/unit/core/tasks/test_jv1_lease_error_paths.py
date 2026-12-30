"""Error/edge branches of the JV1 lease + dispatch work (no database needed)."""
from __future__ import annotations

from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from src.core import processing_authority as pa
from src.core.tasks import document_recovery, ingestion_tasks
from src.documents.application.upload_document_use_case import UploadDocumentUseCase


def _grant() -> pa.ProcessingAuthority:
    return pa.ProcessingAuthority(
        tenant_id=uuid4(), document_id=uuid4(), revision_id=None, generation=3,
        stage=pa.ProcessingStage.INGESTION, attempt_id=uuid4(), owner_token=uuid4(), fencing_token=9,
    )


@pytest.mark.asyncio
async def test_authority_lost_recording_never_raises_and_still_logs_the_original_error(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    @asynccontextmanager
    async def broken_session():
        raise ConnectionError("database unavailable")
        yield  # pragma: no cover

    monkeypatch.setattr(ingestion_tasks, "get_raw_session", broken_session)
    grant = _grant()
    with caplog.at_level("WARNING", logger=ingestion_tasks.logger.name):
        await ingestion_tasks._record_authority_lost(
            grant=grant, error=pa.ProcessingAuthorityLost("lost"), original_error=ValueError("boom")
        )
    messages = [r.getMessage() for r in caplog.records]
    assert "document_processing_authority_lost_record_failed" in messages
    fenced = [r for r in caplog.records if r.getMessage() == "document_processing_original_error_fenced_out"]
    assert fenced and fenced[0].original_error == "boom" and fenced[0].fencing_token == 9


@pytest.mark.asyncio
async def test_authority_lost_without_a_cause_logs_no_fenced_out_record(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    session = MagicMock(rollback=AsyncMock(), commit=AsyncMock())

    @asynccontextmanager
    async def fake_session():
        yield session

    monkeypatch.setattr(ingestion_tasks, "get_raw_session", fake_session)
    monkeypatch.setattr(
        ingestion_tasks, "processing_authority",
        MagicMock(record_authority_lost=AsyncMock(return_value=False)),
    )
    with caplog.at_level("WARNING", logger=ingestion_tasks.logger.name):
        await ingestion_tasks._record_authority_lost(grant=_grant(), error=pa.ProcessingAuthorityLost("x"))
    session.rollback.assert_awaited_once()
    session.commit.assert_not_awaited()
    assert not [r for r in caplog.records if "fenced_out" in r.getMessage()]


@pytest.mark.asyncio
@pytest.mark.parametrize(("generation", "commits"), [(5, 1), (None, 0)])
async def test_reserve_generation_commits_only_when_a_generation_exists(generation, commits) -> None:
    repo = MagicMock()
    repo.begin_processing_generation = AsyncMock(return_value=generation)
    repo.commit = AsyncMock()
    use_case = UploadDocumentUseCase(
        document_repository=repo, storage_service=MagicMock(), project_repository=MagicMock()
    )
    assert await use_case.reserve_processing_generation(uuid4(), uuid4()) == generation
    assert repo.commit.await_count == commits


@pytest.mark.asyncio
async def test_mark_dispatch_unconfirmed_delegates_to_the_repository() -> None:
    repo = MagicMock()
    repo.mark_processing_dispatch_unconfirmed = AsyncMock()
    use_case = UploadDocumentUseCase(
        document_repository=repo, storage_service=MagicMock(), project_repository=MagicMock()
    )
    doc, tenant = uuid4(), uuid4()
    await use_case.mark_dispatch_unconfirmed(doc, tenant, 4)
    repo.mark_processing_dispatch_unconfirmed.assert_awaited_once_with(tenant, doc, 4)


@pytest.mark.parametrize(
    ("metadata", "expected"),
    [
        ({"processing_failure": {"error_class": "ProcessingAuthorityLost"}}, "ProcessingAuthorityLost"),
        ({"analysis_failure_message": "limit"}, "limit"),
        ({"processing_failure": {}}, None),
        ({}, None),
    ],
)
def test_metadata_error_sources(metadata, expected) -> None:
    assert document_recovery._metadata_error(metadata) == expected


@pytest.mark.parametrize(
    ("metadata", "expected"),
    [
        ({"processing_recovery": {"original_error": "boom"}}, "boom"),
        ({"processing_recovery": {"original_error": ""}}, None),
        ({"processing_recovery": "garbage"}, None),
        ({}, None),
    ],
)
def test_carried_original_error(metadata, expected) -> None:
    assert document_recovery._carried_original_error(metadata) == expected
