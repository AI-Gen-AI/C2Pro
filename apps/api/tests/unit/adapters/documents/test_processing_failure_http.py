"""T7 wire contract with synthetic failures and private diagnostics."""

from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.core.auth.dependencies import get_current_user
from src.core.auth.models import User, UserRole
from src.core.database import get_session
from src.core.security import get_current_tenant_id, get_current_user_id_with_bearer
from src.core.tasks.time_limits import PROCESSING_TIME_LIMIT_MESSAGE_ES
from src.documents.adapters.http import router as documents
from src.documents.application.dtos import DocumentLifecycleStatus, FailureCode
from src.documents.application.processing_failure import public_processing_failure
from src.documents.application.retry_policy import RetryContext
from src.documents.domain.models import Document, DocumentStatus, DocumentType
from src.projects.adapters.http import router as projects

TENANT = UUID(int=1)
PROJECT = UUID(int=2)
DOC = UUID(int=3)
USER = UUID(int=4)
REVISION = UUID(int=5)
RAW = "Traceback (synthetic): private/parser/source.py - TEST_SECRET"
FAILURE_AT = datetime(2026, 12, 21, 9, 30)


def make_document(status=DocumentStatus.ERROR, metadata=None, parsing_error=RAW):
    return Document(
        id=DOC,
        tenant_id=TENANT,
        project_id=PROJECT,
        document_type=DocumentType.CONTRACT,
        filename="contrato-sintetico.pdf",
        upload_status=status,
        parsing_error=parsing_error,
        document_metadata=metadata or {},
        updated_at=FAILURE_AT,
    )


@pytest.mark.parametrize(
    ("status", "metadata", "error", "guard", "code", "retryable"),
    [
        (DocumentLifecycleStatus.ERROR, {}, RAW, None, "INGESTION_FAILED", True),
        (
            DocumentLifecycleStatus.ERROR,
            {},
            PROCESSING_TIME_LIMIT_MESSAGE_ES,
            None,
            "PROCESSING_TIME_LIMIT",
            True,
        ),
        (DocumentLifecycleStatus.FAILED_RETRYABLE, {}, None, None, "ANALYSIS_FAILED", True),
        (
            DocumentLifecycleStatus.FAILED_RETRYABLE,
            {"analysis_failure_code": "PROCESSING_TIME_LIMIT", "analysis_failure_message": RAW},
            None,
            None,
            "PROCESSING_TIME_LIMIT",
            True,
        ),
        (
            DocumentLifecycleStatus.ERROR,
            {
                "processing_recovery": {
                    "outcome": "fail_retryable",
                    "reason": "attempts_exhausted",
                    "original_error": RAW,
                }
            },
            RAW,
            None,
            "RECOVERY_EXHAUSTED",
            True,
        ),
        (
            DocumentLifecycleStatus.ERROR,
            {
                "processing_recovery": {
                    "outcome": "fail_retryable",
                    "reason": "configuration_required",
                }
            },
            RAW,
            None,
            "SETUP_REQUIRED",
            False,
        ),
        (
            DocumentLifecycleStatus.ERROR,
            {
                "processing_recovery": {
                    "outcome": "fail_retryable",
                    "reason": "n4_only_manual_review_required",
                }
            },
            RAW,
            None,
            "MANUAL_REVIEW_REQUIRED",
            False,
        ),
        (
            DocumentLifecycleStatus.ERROR,
            {"n4_only_pilot": {}},
            RAW,
            None,
            "MANUAL_REVIEW_REQUIRED",
            False,
        ),
        (
            DocumentLifecycleStatus.FAILED_RETRYABLE,
            {},
            RAW,
            FailureCode.RETRY_UNAVAILABLE,
            "RETRY_UNAVAILABLE",
            False,
        ),
        (
            DocumentLifecycleStatus.ERROR,
            {},
            RAW,
            FailureCode.N4_PRIOR_RUN_RECONCILIATION_REQUIRED,
            "N4_PRIOR_RUN_RECONCILIATION_REQUIRED",
            False,
        ),
    ],
)
def test_projection_allowlists_reasons_and_never_serializes_internal_fields(
    status,
    metadata,
    error,
    guard,
    code,
    retryable,
):
    failure = public_processing_failure(
        make_document(metadata=metadata, parsing_error=error),
        status,
        context=RetryContext(
            prior_usage=guard is FailureCode.N4_PRIOR_RUN_RECONCILIATION_REQUIRED,
            phase="RUNNING" if guard is FailureCode.RETRY_UNAVAILABLE else None,
            lease_valid=guard is FailureCode.RETRY_UNAVAILABLE,
        ),
    )
    assert failure is not None
    assert (failure.code, failure.retryable) == (code, retryable)
    assert failure.failed_at == FAILURE_AT.replace(tzinfo=UTC)
    assert "TEST_SECRET" not in failure.model_dump_json()
    assert set(failure.model_dump()) == {"code", "message", "failed_at", "retryable"}


@pytest.mark.parametrize(
    "status",
    [
        DocumentLifecycleStatus.PROCESSING,
        DocumentLifecycleStatus.REVIEW_REQUIRED,
        DocumentLifecycleStatus.ANALYZED,
        DocumentLifecycleStatus.NEEDS_CHANGES,
    ],
)
def test_pending_recovery_review_and_success_are_not_terminal_processing_failures(status):
    document = make_document(metadata={"processing_failure": {"original_error": RAW}})
    assert public_processing_failure(document, status) is None


@pytest.mark.parametrize(
    ("metadata", "expected"),
    [
        (
            {"analysis_failure_message": PROCESSING_TIME_LIMIT_MESSAGE_ES},
            FailureCode.PROCESSING_TIME_LIMIT,
        ),
        ({"analysis_failure_message": RAW}, FailureCode.ANALYSIS_FAILED),
    ],
)
def test_timeout_compatibility_does_not_echo_untrusted_legacy_text(metadata, expected):
    doc = make_document(metadata=metadata)
    failure = public_processing_failure(doc, DocumentLifecycleStatus.FAILED_RETRYABLE)
    assert failure is not None and failure.code is expected
    assert RAW not in failure.message
    assert documents._analysis_failure_message(doc, DocumentLifecycleStatus.FAILED_RETRYABLE) == (
        PROCESSING_TIME_LIMIT_MESSAGE_ES if expected is FailureCode.PROCESSING_TIME_LIMIT else None
    )


def test_only_a_reached_spending_limit_uses_the_approved_message():
    doc = make_document()
    reached = public_processing_failure(
        doc, DocumentLifecycleStatus.ERROR, blocker_code="N4_BUDGET_EXCEEDED"
    )
    missing = public_processing_failure(
        doc, DocumentLifecycleStatus.ERROR, blocker_code="N4_BUDGET_NOT_CONFIGURED"
    )
    assert reached is not None and reached.message == (
        "Se ha alcanzado el tope de gasto de IA del proyecto. Un administrador del proyecto tiene que ampliarlo antes de volver a analizar."
    )
    assert missing is not None and "falta configurar el tope de gasto de IA" in missing.message
    assert "tiene que fijarlo" in missing.message
    assert not reached.retryable and not missing.retryable


def test_missing_timestamp_is_null_not_a_made_up_date():
    document = make_document()
    document.updated_at = None
    failure = public_processing_failure(document, DocumentLifecycleStatus.ERROR)
    assert failure is not None and failure.failed_at is None


@pytest.fixture
def route_client(monkeypatch):
    doc = make_document()
    stmt_results = SimpleNamespace(scalars=lambda: SimpleNamespace(first=lambda: doc))
    project_session = AsyncMock()
    project_session.execute.side_effect = [stmt_results, [(DOC, True, None, False, None, None, None)]]
    project = SimpleNamespace(
        id=PROJECT,
        tenant_id=TENANT,
        name="Proyecto sintético",
        project_type="construction",
        code=None,
        description=None,
        status="draft",
        project_phase=None,
        coherence_score=None,
        metadata_json={},
        currency="EUR",
        estimated_budget=None,
    )

    @asynccontextmanager
    async def project_scope(tenant_id):
        assert tenant_id == TENANT
        yield project_session

    monkeypatch.setattr(projects, "get_session_with_tenant", project_scope)
    allowed = AsyncMock(
        side_effect=lambda _, p, t: project if (p, t) == (PROJECT, TENANT) else None
    )
    monkeypatch.setattr(projects, "_get_project_for_tenant", allowed)
    app = FastAPI()
    app.include_router(documents.router)
    app.include_router(projects.router)
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=USER, tenant_id=TENANT)
    app.dependency_overrides[get_current_user_id_with_bearer] = lambda: USER
    app.dependency_overrides[get_current_tenant_id] = lambda: TENANT
    app.dependency_overrides[get_session] = lambda: AsyncMock(
        execute=AsyncMock(return_value=[(DOC, True, None, False, None, None, None)])
    )
    app.dependency_overrides[documents.get_get_document_with_clauses_use_case] = lambda: (
        SimpleNamespace(execute=AsyncMock(return_value=doc))
    )
    app.dependency_overrides[documents.get_list_documents_use_case] = lambda: SimpleNamespace(
        execute=AsyncMock(return_value=([doc], 1))
    )
    return TestClient(app), project_session


def test_document_detail_list_and_project_expose_same_safe_failure(route_client):
    client, _ = route_client
    detail = client.get(f"/documents/{DOC}")
    listing = client.get(f"/projects/{PROJECT}/documents")
    project = client.get(f"/projects/{PROJECT}")
    for response in [detail, listing, project]:
        assert response.status_code == 200, response.text
        assert "TEST_SECRET" not in response.text
    failure = detail.json()["processing_failure"]
    assert failure["code"] == "N4_PRIOR_RUN_RECONCILIATION_REQUIRED"
    assert detail.json()["parsing_error"] is None
    assert listing.json()["items"][0]["processing_failure"] == failure
    assert listing.json()["items"][0]["retryable"] is False
    assert project.json()["processing_failure"] == {**failure, "document_id": str(DOC)}
    assert project.headers["etag"] == '"v1"'


def test_history_does_not_inherit_current_failure_and_missing_projects_remain_404(route_client):
    client, project_session = route_client
    historical = client.get(f"/documents/{DOC}?revision_id={REVISION}")
    assert historical.status_code == 200 and historical.json()["processing_failure"] is None
    assert "TEST_SECRET" not in historical.text
    assert client.get(f"/projects/{REVISION}").status_code == 404
    project_session.execute.assert_not_awaited()


def test_runtime_schema_declares_document_and_project_failure(route_client):
    client, _ = route_client
    schema = client.get("/openapi.json").json()
    schemas = schema["components"]["schemas"]
    for model in ["DocumentDetailResponse", "DocumentListItem", "ProjectDetailResponse"]:
        assert "processing_failure" in schemas[model]["properties"]
    assert schemas["ProcessingFailure"]["required"] == ["code", "message", "retryable", "failed_at"]


@pytest.mark.parametrize("role, expected", [(UserRole.VIEWER, 403), (UserRole.USER, 200)])
def test_refresh_excel_source_units_requires_write_permission(monkeypatch, role, expected):
    app = FastAPI()
    app.include_router(documents.router)
    app.dependency_overrides[get_current_user] = lambda: User(
        id=USER, tenant_id=TENANT, role=role, is_active=True,
    )
    app.dependency_overrides[get_current_tenant_id] = lambda: TENANT
    session = AsyncMock()
    app.dependency_overrides[get_session] = lambda: session
    service = AsyncMock(return_value={"updated": True})
    get_storage = Mock()
    app.dependency_overrides[documents.get_storage_service] = lambda: get_storage()
    monkeypatch.setattr(documents, "reextract_budget_source_units", service)

    response = TestClient(app).post(
        f"/projects/{PROJECT}/documents/{DOC}/reextract-source-units",
        params={"expected_revision_id": str(REVISION), "expected_blob_hash": "a" * 64},
    )

    assert response.status_code == expected, response.text
    if role is UserRole.VIEWER:
        service.assert_not_awaited()
        get_storage.assert_not_called()
        session.execute.assert_not_awaited()
        session.commit.assert_not_awaited()
    else:
        service.assert_awaited_once()


@pytest.mark.parametrize("prior_usage", [True, False])
def test_rejected_document_only_offers_retry_when_post_can_queue(monkeypatch, prior_usage):
    doc = make_document(status=DocumentStatus.NEEDS_CHANGES, parsing_error=None)
    app = FastAPI()
    app.include_router(documents.router)
    session = AsyncMock(
        execute=AsyncMock(return_value=[(DOC, prior_usage, None, False, None, None, None)])
    )
    repo = SimpleNamespace(
        session=session,
        get_by_id=AsyncMock(return_value=doc),
        update_metadata=AsyncMock(),
        update_status=AsyncMock(),
        begin_processing_generation=AsyncMock(return_value=2),
        commit=AsyncMock(),
        refresh=AsyncMock(),
    )
    enqueue = Mock(return_value="synthetic-task")
    monkeypatch.setattr(documents, "lock_retry_state", AsyncMock())
    monkeypatch.setattr(documents, "_enqueue_document_processing", enqueue)
    app.dependency_overrides[get_current_user_id_with_bearer] = lambda: USER
    app.dependency_overrides[get_current_tenant_id] = lambda: TENANT
    app.dependency_overrides[get_session] = lambda: session
    app.dependency_overrides[documents.get_document_repository] = lambda: repo
    app.dependency_overrides[documents.get_list_documents_use_case] = lambda: SimpleNamespace(
        execute=AsyncMock(return_value=([doc], 1)),
    )

    with TestClient(app) as client:
        listing = client.get(f"/projects/{PROJECT}/documents")
        assert listing.status_code == 200, listing.text
        item = listing.json()["items"][0]
        assert item["lifecycle_status"] == "needs_changes"
        assert item["retryable"] is not prior_usage
        response = client.post(f"/projects/{PROJECT}/documents/{DOC}/reprocess")

    assert response.status_code == (409 if prior_usage else 202), response.text
    if prior_usage:
        repo.update_metadata.assert_not_awaited()
        repo.update_status.assert_not_awaited()
        repo.begin_processing_generation.assert_not_awaited()
        repo.commit.assert_not_awaited()
        enqueue.assert_not_called()
    else:
        repo.begin_processing_generation.assert_awaited_once()
        repo.commit.assert_awaited_once()
        enqueue.assert_called_once_with(DOC, generation=2)
