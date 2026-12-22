"""#711 explicit Retry resets the automatic recovery budget."""
from __future__ import annotations

from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from src.documents.adapters.http import router
from src.documents.application.retry_policy import RetryContext
from src.documents.domain.models import Document, DocumentStatus, DocumentType


@pytest.fixture(autouse=True)
def isolated_retry_context(monkeypatch):
    lock = AsyncMock(return_value=None)
    monkeypatch.setattr(router, "lock_retry_state", lock)

    async def context(_session, _tenant, _project, document_ids):
        operation = lock.return_value
        return {
            doc_id: RetryContext(
                phase=operation.phase if operation else None,
                lease_valid=operation.lease_valid if operation else False,
                outcome=operation.outcome if operation and operation.phase == "PENDING" else None,
            )
            for doc_id in document_ids
        }

    monkeypatch.setattr(router, "read_failure_contexts", context)
    monkeypatch.setattr(router, "read_missing_n4_cap_ids", AsyncMock(return_value=set()))
    return lock


def _repo_without_prior_n4_receipts() -> Mock:
    """Normal retry tests explicitly attest an empty financial ledger."""
    repo = Mock()
    repo.session.execute = AsyncMock(
        return_value=Mock(scalar_one=Mock(return_value=False)),
    )
    repo.update_metadata = AsyncMock()
    return repo


@pytest.mark.asyncio
async def test_reprocess_resets_recovery_and_marks_current_retry_without_touching_business_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id = uuid4()
    project_id = uuid4()
    document_id = uuid4()
    document = Document(
        id=document_id,
        project_id=project_id,
        tenant_id=tenant_id,
        document_type=DocumentType.CONTRACT,
        filename="contract.pdf",
        upload_status=DocumentStatus.ERROR,
        document_metadata={
            "processing_recovery": {
                "stage": DocumentStatus.PARSING.value,
                "generation": "v1:legacy",
                "attempts": 3,
            },
            "business_metadata": "preserve-me",
        },
    )

    repo = _repo_without_prior_n4_receipts()
    repo.get_by_id = AsyncMock(return_value=document)

    async def _update_status(_tenant_id, _document_id, status, **_kwargs):
        document.upload_status = status

    async def _update_metadata(_tenant_id, _document_id, metadata):
        document.document_metadata = metadata

    repo.update_status = AsyncMock(side_effect=_update_status)
    repo.update_metadata = AsyncMock(side_effect=_update_metadata)
    repo.commit = AsyncMock()
    repo.refresh = AsyncMock()
    repo.begin_processing_generation = AsyncMock(return_value=2)
    enqueued: list[int | None] = []
    monkeypatch.setattr(
        router,
        "_enqueue_document_processing",
        lambda _document_id, generation=None: enqueued.append(generation) or "retry-task",
    )

    response = await router.reprocess_document_endpoint(
        project_id=project_id,
        document_id=document_id,
        user_id=uuid4(),
        tenant_id=tenant_id,
        repo=repo,
        pending_review_lookup=lambda _tenant_id, _document_ids: {},
    )

    repo.update_metadata.assert_awaited_once_with(
        tenant_id,
        document_id,
        {"business_metadata": "preserve-me", "processing_retry_version": 1},
    )
    assert response.task_id == "retry-task"
    assert document.document_metadata == {"business_metadata": "preserve-me", "processing_retry_version": 1}
    # #711: an explicit reprocess supersedes every earlier processing attempt.
    repo.begin_processing_generation.assert_awaited_once_with(tenant_id, document_id)
    assert enqueued == [2]



@pytest.mark.asyncio
async def test_failed_retryable_analysis_is_allowed_to_reprocess(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id = uuid4()
    project_id = uuid4()
    document_id = uuid4()
    document = Document(
        id=document_id,
        project_id=project_id,
        tenant_id=tenant_id,
        document_type=DocumentType.CONTRACT,
        filename="contract.pdf",
        upload_status=DocumentStatus.PARSED_PENDING_ANALYSIS,
        document_metadata={"analysis_last_attempt_incomplete": True},
    )
    repo = _repo_without_prior_n4_receipts()
    repo.get_by_id = AsyncMock(return_value=document)

    async def _update_status(_tenant_id, _document_id, new_status, **_kwargs):
        document.upload_status = new_status

    repo.update_status = AsyncMock(side_effect=_update_status)
    repo.update_metadata = AsyncMock()
    repo.commit = AsyncMock()
    repo.refresh = AsyncMock()
    repo.begin_processing_generation = AsyncMock(return_value=3)
    monkeypatch.setattr(
        router,
        "_enqueue_document_processing",
        lambda _document_id, generation=None: "retry-analysis",
    )

    response = await router.reprocess_document_endpoint(
        project_id=project_id,
        document_id=document_id,
        user_id=uuid4(),
        tenant_id=tenant_id,
        repo=repo,
        pending_review_lookup=lambda _tenant_id, _document_ids: {},
    )

    assert response.task_id == "retry-analysis"
    repo.update_status.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("stored_status", "metadata", "pending_reviews", "expected_lifecycle"),
    [
        (DocumentStatus.UPLOADED, {}, {}, "uploaded"),
        (DocumentStatus.PARSING, {}, {}, "processing"),
        (DocumentStatus.PARSED, {}, {}, "parsed"),
        (
            DocumentStatus.PARSED_PENDING_ANALYSIS,
            {},
            {},
            "analysis_pending",
        ),
        (
            DocumentStatus.PARSED_PENDING_ANALYSIS,
            {},
            "pending",
            "review_required",
        ),
        (DocumentStatus.ANALYZED, {}, {}, "analyzed"),
    ],
)
async def test_reprocess_rejects_every_non_retryable_lifecycle_without_mutation(
    isolated_retry_context,
    stored_status: DocumentStatus,
    metadata: dict,
    pending_reviews: object,
    expected_lifecycle: str,
) -> None:
    tenant_id = uuid4()
    project_id = uuid4()
    document_id = uuid4()
    document = Document(
        id=document_id,
        project_id=project_id,
        tenant_id=tenant_id,
        document_type=DocumentType.CONTRACT,
        filename="contract.pdf",
        upload_status=stored_status,
        document_metadata=metadata,
    )
    repo = _repo_without_prior_n4_receipts()
    repo.get_by_id = AsyncMock(return_value=document)
    repo.update_status = AsyncMock()
    repo.update_metadata = AsyncMock()
    repo.commit = AsyncMock()
    repo.refresh = AsyncMock()

    isolated_retry_context.return_value = Mock(phase="RUNNING", lease_valid=True)
    pending_lookup = (
        {document_id: (1, uuid4())} if pending_reviews == "pending" else {}
    )

    with pytest.raises(router.HTTPException) as exc_info:
        await router.reprocess_document_endpoint(
            project_id=project_id,
            document_id=document_id,
            user_id=uuid4(),
            tenant_id=tenant_id,
            repo=repo,
            pending_review_lookup=lambda _tenant_id, _document_ids: pending_lookup,
        )

    assert exc_info.value.status_code == 409
    assert expected_lifecycle in str(exc_info.value.detail)
    repo.update_status.assert_not_awaited()
    repo.update_metadata.assert_not_awaited()
    repo.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_reprocess_binds_complete_expected_authority_tuple(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id = uuid4()
    project_id = uuid4()
    document_id = uuid4()
    revision_id = uuid4()
    document = Document(
        id=document_id,
        project_id=project_id,
        tenant_id=tenant_id,
        document_type=DocumentType.CONTRACT,
        filename="contract.pdf",
        upload_status=DocumentStatus.ERROR,
        document_metadata={},
    )
    repo = _repo_without_prior_n4_receipts()
    repo.get_by_id = AsyncMock(return_value=document)

    async def _update_status(_tenant_id, _document_id, new_status, **_kwargs):
        document.upload_status = new_status

    repo.update_status = AsyncMock(side_effect=_update_status)
    repo.update_metadata = AsyncMock()
    repo.commit = AsyncMock()
    repo.refresh = AsyncMock()
    repo.begin_processing_generation = AsyncMock(return_value=3)
    monkeypatch.setattr(
        router,
        "_enqueue_document_processing",
        lambda _document_id, generation=None: "retry-bound",
    )

    response = await router.reprocess_document_endpoint(
        project_id=project_id,
        document_id=document_id,
        user_id=uuid4(),
        tenant_id=tenant_id,
        repo=repo,
        pending_review_lookup=lambda _tenant_id, _document_ids: {},
        expected_revision_id=revision_id,
        expected_generation=2,
        expected_stage="INGESTION",
        expected_phase="PENDING",
        expected_outcome="ingestion_failed",
    )

    assert response.task_id == "retry-bound"
    repo.begin_processing_generation.assert_awaited_once_with(
        tenant_id,
        document_id,
        expected_revision_id=revision_id,
        expected_generation=2,
        expected_stage="INGESTION",
        expected_phase="PENDING",
        expected_outcome="ingestion_failed",
    )
    repo.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_reprocess_authority_mismatch_fails_before_commit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id = uuid4()
    project_id = uuid4()
    document_id = uuid4()
    revision_id = uuid4()
    document = Document(
        id=document_id,
        project_id=project_id,
        tenant_id=tenant_id,
        document_type=DocumentType.CONTRACT,
        filename="contract.pdf",
        upload_status=DocumentStatus.ERROR,
        document_metadata={},
    )
    repo = _repo_without_prior_n4_receipts()
    repo.get_by_id = AsyncMock(return_value=document)
    repo.update_status = AsyncMock()
    repo.update_metadata = AsyncMock()
    repo.commit = AsyncMock()
    repo.refresh = AsyncMock()
    repo.begin_processing_generation = AsyncMock(
        side_effect=router.ProcessingAuthorityLost("authority changed")
    )
    monkeypatch.setattr(
        router,
        "_enqueue_document_processing",
        lambda *_args, **_kwargs: pytest.fail("must not enqueue on authority mismatch"),
    )

    with pytest.raises(router.HTTPException) as exc_info:
        await router.reprocess_document_endpoint(
            project_id=project_id,
            document_id=document_id,
            user_id=uuid4(),
            tenant_id=tenant_id,
            repo=repo,
            pending_review_lookup=lambda _tenant_id, _document_ids: {},
            expected_revision_id=revision_id,
            expected_generation=2,
            expected_stage="INGESTION",
            expected_phase="PENDING",
            expected_outcome="ingestion_failed",
        )

    assert exc_info.value.status_code == 409
    assert "authority changed" in str(exc_info.value.detail).lower()
    repo.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_reprocess_rejects_partial_expected_authority_without_mutation() -> None:
    tenant_id = uuid4()
    project_id = uuid4()
    document_id = uuid4()
    document = Document(
        id=document_id,
        project_id=project_id,
        tenant_id=tenant_id,
        document_type=DocumentType.CONTRACT,
        filename="contract.pdf",
        upload_status=DocumentStatus.ERROR,
        document_metadata={},
    )
    repo = _repo_without_prior_n4_receipts()
    repo.get_by_id = AsyncMock(return_value=document)
    repo.update_status = AsyncMock()
    repo.update_metadata = AsyncMock()
    repo.commit = AsyncMock()
    repo.refresh = AsyncMock()
    repo.begin_processing_generation = AsyncMock()

    with pytest.raises(router.HTTPException) as exc_info:
        await router.reprocess_document_endpoint(
            project_id=project_id,
            document_id=document_id,
            user_id=uuid4(),
            tenant_id=tenant_id,
            repo=repo,
            pending_review_lookup=lambda _tenant_id, _document_ids: {},
            expected_revision_id=uuid4(),
        )

    assert exc_info.value.status_code == 422
    repo.update_status.assert_not_awaited()
    repo.begin_processing_generation.assert_not_awaited()
    repo.commit.assert_not_awaited()



@pytest.mark.asyncio
@pytest.mark.parametrize(("stored_status", "phase", "lease_valid", "allowed"), [
    (DocumentStatus.PARSING, "RUNNING", False, True),
    (DocumentStatus.PARSED_PENDING_ANALYSIS, "RUNNING", False, True),
    (DocumentStatus.PARSING, "CLAIMED", True, False),
    (DocumentStatus.PARSED_PENDING_ANALYSIS, "RUNNING", True, False),
    (DocumentStatus.UPLOADED, None, False, True),
    (DocumentStatus.UPLOADED, "PENDING", False, False),
    (DocumentStatus.UPLOADED, "CLAIMED", True, False),
])
async def test_reprocess_expired_authority_or_unqueued_upload(
    monkeypatch, isolated_retry_context, stored_status, phase, lease_valid, allowed,
):
    document = Document(
        id=uuid4(), project_id=uuid4(), tenant_id=uuid4(),
        document_type=DocumentType.CONTRACT, filename="synthetic.pdf",
        upload_status=stored_status, document_metadata={},
    )
    repo = _repo_without_prior_n4_receipts()
    repo.get_by_id = AsyncMock(return_value=document)
    repo.update_status = AsyncMock()
    repo.begin_processing_generation = AsyncMock(return_value=4)
    repo.commit = AsyncMock()
    repo.refresh = AsyncMock()
    isolated_retry_context.return_value = (
        None if phase is None else Mock(phase=phase, lease_valid=lease_valid, outcome=None)
    )
    enqueue = Mock(return_value="task")
    monkeypatch.setattr(router, "_enqueue_document_processing", enqueue)
    kwargs = {
        "project_id": document.project_id, "document_id": document.id, "user_id": uuid4(),
        "tenant_id": document.tenant_id, "repo": repo,
        "pending_review_lookup": lambda *_: {},
    }
    if allowed:
        response = await router.reprocess_document_endpoint(**kwargs)
        assert response.task_id == "task"
        enqueue.assert_called_once_with(document.id, generation=4)
        repo.commit.assert_awaited_once()
    else:
        with pytest.raises(router.HTTPException) as exc:
            await router.reprocess_document_endpoint(**kwargs)
        assert exc.value.status_code == 409
        enqueue.assert_not_called()
        repo.commit.assert_not_awaited()
