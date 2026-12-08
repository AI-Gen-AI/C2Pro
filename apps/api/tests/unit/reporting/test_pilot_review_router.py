"""HTTP checks for authenticated, source-bound P5 downloads."""

from __future__ import annotations

import io
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID

import fitz
import pytest
from docx import Document
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient

from src.core.auth.dependencies import get_current_user
from src.reporting.adapters.http import pilot_review_router as adapter
from src.reporting.application.build_pilot_review_report import (
    CONTROLS,
    ReviewNotAvailable,
    project_review,
)

TENANT = UUID(int=1)
PROJECT = UUID(int=2)
DOC = UUID(int=3)
REV = UUID(int=4)


def _snapshot():
    return {
        "items": [],
        "total": 0,
        "selective_reviews": [
            {
                "document_id": str(DOC),
                "document_revision_id": str(REV),
                "finding_count": 0,
                "control_coverage": [
                    {"epc_control_id": c, "status": "NO_EVALUADO"} for c in CONTROLS
                ],
            }
        ],
    }


def _app():
    app = FastAPI()
    app.include_router(adapter.router, prefix="/api/v1/projects")
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(tenant_id=TENANT)
    return app


@pytest.mark.asyncio
@pytest.mark.parametrize("fmt,mime", [("pdf", adapter.PDF), ("docx", adapter.DOCX)])
async def test_download_selected_revision_and_no_cache(monkeypatch, fmt, mime):
    result = project_review(
        _snapshot(),
        project="Ficticio",
        document_id=str(DOC),
        revision_id=str(REV),
    )
    load = AsyncMock(return_value=result)
    monkeypatch.setattr(adapter, "load_pilot_review", load)
    async with AsyncClient(transport=ASGITransport(app=_app()), base_url="http://test") as client:
        response = await client.get(
            f"/api/v1/projects/{PROJECT}/reports/review.{fmt}",
            params={"document_id": str(DOC), "document_revision_id": str(REV)},
        )
    assert response.status_code == 200
    assert response.headers["content-type"] == mime
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["content-disposition"] == f'attachment; filename="review-{REV}.{fmt}"'
    load.assert_awaited_once_with(PROJECT, TENANT, DOC, REV)
    if fmt == "pdf":
        with fitz.open(stream=response.content, filetype="pdf") as pdf:
            assert len(pdf) >= 3
    else:
        assert len(Document(io.BytesIO(response.content)).tables[0].rows) == 21


@pytest.mark.asyncio
async def test_missing_revision_is_not_replaced_by_another_review(monkeypatch):
    load = AsyncMock(side_effect=ReviewNotAvailable)
    monkeypatch.setattr(adapter, "load_pilot_review", load)
    async with AsyncClient(transport=ASGITransport(app=_app()), base_url="http://test") as client:
        response = await client.get(
            f"/api/v1/projects/{PROJECT}/reports/review.pdf",
            params={"document_id": str(DOC), "document_revision_id": str(REV)},
        )
        invalid = await client.get(f"/api/v1/projects/{PROJECT}/reports/review.pdf")
    assert response.status_code == 404
    assert invalid.status_code == 422
    load.assert_awaited_once_with(PROJECT, TENANT, DOC, REV)


@pytest.mark.asyncio
async def test_source_ownership_before_alert_read(monkeypatch):
    from src.alerts.adapters.http import router as alerts_router

    session = MagicMock()

    @asynccontextmanager
    async def read_only(*args):
        yield session

    repository = MagicMock()
    repository.get_by_id = AsyncMock(return_value=None)
    read_alerts = AsyncMock()
    monkeypatch.setattr(adapter, "get_session_factory", lambda: None)
    monkeypatch.setattr(adapter, "journey_read_session", read_only)
    monkeypatch.setattr(adapter, "SQLAlchemyProjectRepository", lambda s: repository)
    monkeypatch.setattr(alerts_router, "list_project_alerts", read_alerts)
    with pytest.raises(HTTPException) as exc:
        await adapter.load_pilot_review(PROJECT, TENANT, DOC, REV)
    assert exc.value.status_code == 404
    repository.get_by_id.assert_awaited_once_with(PROJECT, TENANT)
    read_alerts.assert_not_called()


@pytest.mark.asyncio
async def test_source_reuses_unfiltered_b1_alert_response(monkeypatch):
    from src.alerts.adapters.http import router as alerts_router

    session = MagicMock()
    session.scalar = AsyncMock(return_value="Contrato sintético.pdf")

    @asynccontextmanager
    async def read_only(*args):
        yield session

    repository = MagicMock()
    repository.get_by_id = AsyncMock(return_value=SimpleNamespace(name="Proyecto ficticio"))
    response = MagicMock()
    response.model_dump.return_value = _snapshot()
    read_alerts = AsyncMock(return_value=response)
    monkeypatch.setattr(adapter, "get_session_factory", lambda: None)
    monkeypatch.setattr(adapter, "journey_read_session", read_only)
    monkeypatch.setattr(adapter, "SQLAlchemyProjectRepository", lambda s: repository)
    monkeypatch.setattr(alerts_router, "list_project_alerts", read_alerts)
    result = await adapter.load_pilot_review(PROJECT, TENANT, DOC, REV)
    assert result.document_id == str(DOC)
    assert result.revision_id == str(REV)
    assert result.document_name == "Contrato sintético.pdf"
    assert len(result.coverage) == 20
    kwargs = read_alerts.await_args.kwargs
    assert kwargs["project_id"] == PROJECT and kwargs["tenant_id"] == TENANT
    assert kwargs["session"] is session
    assert kwargs["status_filter"] is kwargs["category"] is kwargs["severity"] is None
    response.model_dump.assert_called_once_with(mode="json")


def test_p5_openapi_matches_live_route():
    from pathlib import Path

    import yaml

    from src.reporting.adapters.http.router import router

    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    path = "/api/v1/projects/{project_id}/reports/review.{format}"
    checked_in = yaml.safe_load(
        (Path(__file__).resolve().parents[5] / "docs/api/openapi.yaml").read_text(encoding="utf-8")
    )
    assert checked_in["paths"][path] == app.openapi()["paths"][path]


@pytest.mark.asyncio
async def test_foreign_document_rejected_before_alert_read(monkeypatch):
    from src.alerts.adapters.http import router as alerts_router

    session = MagicMock()
    session.scalar = AsyncMock(return_value=None)

    @asynccontextmanager
    async def read_only(*args):
        yield session

    repository = MagicMock()
    repository.get_by_id = AsyncMock(return_value=SimpleNamespace(name="Proyecto ficticio"))
    read_alerts = AsyncMock()
    monkeypatch.setattr(adapter, "get_session_factory", lambda: None)
    monkeypatch.setattr(adapter, "journey_read_session", read_only)
    monkeypatch.setattr(adapter, "SQLAlchemyProjectRepository", lambda s: repository)
    monkeypatch.setattr(alerts_router, "list_project_alerts", read_alerts)
    with pytest.raises(HTTPException) as exc:
        await adapter.load_pilot_review(PROJECT, TENANT, DOC, REV)
    assert exc.value.status_code == 404
    read_alerts.assert_not_called()


@pytest.mark.asyncio
async def test_g6_criterion_7_source_error_never_returns_a_report(monkeypatch):
    load = AsyncMock(side_effect=RuntimeError("Synthetic read failure"))
    monkeypatch.setattr(adapter, "load_pilot_review", load)
    async with AsyncClient(
        transport=ASGITransport(app=_app(), raise_app_exceptions=False),
        base_url="http://test",
    ) as client:
        response = await client.get(
            f"/api/v1/projects/{PROJECT}/reports/review.pdf",
            params={"document_id": str(DOC), "document_revision_id": str(REV)},
        )
    assert response.status_code == 500
    assert "content-disposition" not in response.headers
    assert not response.content.startswith(b"%PDF-")
