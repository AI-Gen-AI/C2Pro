"""Schedule CSV is stored for version review, not queued for automatic analysis."""

from __future__ import annotations

from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.core.database import get_session
from src.core.security import get_current_tenant_id, get_current_user_id_with_bearer
from src.documents.adapters.http import router as documents
from src.documents.application.list_project_documents_use_case import ListProjectDocumentsUseCase
from src.documents.application.upload_document_use_case import UploadDocumentUseCase
from src.documents.domain.models import Document
from src.health.adapters.schedule_source_rows import csv_schedule_rows

CSV = b"Hito,Fecha,Dato\nFIN-01,2027-04-10,fecha prevista fija\n"


@pytest.mark.parametrize(
    ("filename", "content", "published_task"),
    [
        ("plan.CSV", CSV, None),
        ("plan.xlsx", b"synthetic workbook bytes", "task-1"),
        ("outage.xlsx", b"synthetic workbook bytes", None),
    ],
)
def test_upload_and_register_distinguish_source_only_from_queue(
    monkeypatch, filename, content, published_task
):
    project, tenant, user = (uuid4() for _ in range(3))
    saved: list[Document] = []
    source_only = filename.endswith(".CSV")

    async def add(tenant_id, doc):
        assert tenant_id == tenant
        saved.append(doc)

    async def update_status(tenant_id, doc_id, status):
        assert tenant_id == tenant and doc_id == saved[0].id
        saved[0].upload_status = status

    async def update_metadata(tenant_id, doc_id, values):
        assert tenant_id == tenant and doc_id == saved[0].id
        saved[0].document_metadata.update(values)

    repo = Mock(
        add=AsyncMock(side_effect=add),
        commit=AsyncMock(),
        refresh=AsyncMock(),
        update_storage_path=AsyncMock(),
        update_status=AsyncMock(side_effect=update_status),
        update_metadata=AsyncMock(side_effect=update_metadata),
        list_for_project=AsyncMock(side_effect=lambda *_: (saved, len(saved))),
    )
    projects = Mock(
        exists_by_id=AsyncMock(return_value=True), get_by_id=AsyncMock(return_value=object())
    )
    storage = Mock(file_exists=AsyncMock(return_value=False), upload_bytes=AsyncMock())
    revisions = Mock(append_revision=AsyncMock())
    events = Mock(append=AsyncMock())
    uploader = UploadDocumentUseCase(repo, storage, projects, revisions, events)
    reserve = AsyncMock(return_value=1)
    mark_unconfirmed = AsyncMock()
    dispatch = Mock(return_value=published_task)
    snapshot = Mock()
    monkeypatch.setattr(uploader, "reserve_processing_generation", reserve)
    monkeypatch.setattr(uploader, "mark_dispatch_unconfirmed", mark_unconfirmed)
    monkeypatch.setattr(documents, "_enqueue_document_processing", dispatch)
    monkeypatch.setattr(
        "src.documents.application.upload_document_use_case.enqueue_project_snapshot", snapshot
    )

    app = FastAPI()
    app.include_router(documents.router)
    app.dependency_overrides.update(
        {
            get_current_tenant_id: lambda: tenant,
            get_current_user_id_with_bearer: lambda: user,
            get_session: lambda: None,
            documents.get_upload_use_case: lambda: uploader,
            documents.get_list_documents_use_case: lambda: ListProjectDocumentsUseCase(
                repo, projects
            ),
        }
    )
    with TestClient(app) as client:
        path = f"/projects/{project}/documents"
        response = client.post(
            path, data={"document_type": "schedule"}, files={"file": (filename, content)}
        )
        assert response.status_code == 202, response.text
        response = response.json()
        assert response["upload_status"] == "uploaded"
        assert response["task_id"] == published_task
        assert response["processing_status"] == ("stored_for_review" if source_only else "queued")
        status = client.get(path)
        assert status.status_code == 200, status.text
        row = status.json()["items"][0]
        assert row["status"] == response["processing_status"]
        assert row["lifecycle_status"] == "uploaded"
        assert row["retryable"] is False
        assert row["retry_in_progress"] is False
        assert row["status_detail"] == (
            "Schedule source stored. Request review for this exact version."
            if source_only
            else "Upload accepted. Ingestion is queued; analysis has not started."
        )
    revisions.append_revision.assert_awaited_once()
    assert storage.upload_bytes.await_args.args[0] == content
    snapshot.assert_called_once()
    if source_only:
        assert csv_schedule_rows(content, "schedule_forecast")[0].key == "FIN-01"
        reserve.assert_not_awaited()
        dispatch.assert_not_called()
    else:
        reserve.assert_awaited_once()
        dispatch.assert_called_once()
    assert mark_unconfirmed.await_count == int(not source_only and published_task is None)
