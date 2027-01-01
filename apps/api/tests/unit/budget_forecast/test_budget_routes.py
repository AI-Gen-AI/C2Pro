"""Test budget HTTP outcomes in the regular CI coverage lane without a database."""

from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from openpyxl import Workbook

from src.budget_forecast import router as budget_routes
from src.budget_forecast.repository import BudgetForecastRepository, RevisionInput
from src.budget_forecast.summary import (
    BudgetSnapshot,
    BudgetSourceRef,
    BudgetSourceSelection,
    SourceLine,
)
from src.core.auth.dependencies import get_current_user
from src.core.auth.models import User, UserRole
from src.core.database import get_session
from src.core.security import get_current_tenant_id, get_current_user_id_with_bearer
from src.documents.adapters.storage.local_file_storage_service import LocalFileStorageService


class DownloadCopyStorage(LocalFileStorageService):
    @property
    def download_object_is_temporary(self) -> bool:
        return True


@dataclass
class BudgetAPI:
    client: AsyncClient
    repository: AsyncMock
    tenant_id: UUID
    project_id: UUID
    selection: BudgetSourceSelection
    user: User

    def url(self, suffix: str = "summary") -> str:
        return f"/api/v1/projects/{self.project_id}/budget/{suffix}"

    async def choose_forecast(self):
        return await self.client.put(
            self.url("sources/forecast"), json=self.selection.model_dump(mode="json")
        )


@pytest_asyncio.fixture
async def budget_api(monkeypatch, tmp_path: Path):
    repository = AsyncMock(spec=BudgetForecastRepository)
    repository.project_exists.return_value = True
    repository.snapshots.return_value = {}
    tenant_id, project_id = uuid4(), uuid4()
    session = object()
    user = User(id=uuid4(), tenant_id=tenant_id, is_active=True, role=UserRole.USER)

    def scoped_repo(db, tenant, project):
        assert (db, tenant, project) == (session, tenant_id, project_id)
        return repository

    monkeypatch.setattr(budget_routes, "BudgetForecastRepository", scoped_repo)
    app = FastAPI()
    app.include_router(budget_routes.router, prefix="/api/v1")
    app.dependency_overrides.update(
        {
            get_session: lambda: session,
            get_current_tenant_id: lambda: tenant_id,
            get_current_user_id_with_bearer: lambda: user.id,
            get_current_user: lambda: user,
            budget_routes.get_budget_source_storage: lambda: DownloadCopyStorage(tmp_path),
        }
    )
    selection = BudgetSourceSelection(document_id=uuid4(), revision_id=uuid4())
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield BudgetAPI(client, repository, tenant_id, project_id, selection, user)


@pytest.mark.parametrize(
    ("has_contracted", "status", "reason"),
    [(False, "not_comparable", "missing_contracted"), (True, "partial", "excluded_rows_or_sheets")],
)
@pytest.mark.asyncio
async def test_selected_partial_revision_lists_exclusions_after_readback(
    budget_api, tmp_path, has_contracted, status, reason
):
    path = tmp_path / "forecast.xlsx"
    book = Workbook()
    sheet = book.active
    sheet.title = "Partidas"
    sheet.append(["Código", "Importe (EUR)"])
    sheet.append(["A.01", 120])
    sheet.append(["A.02", "=45+6"])
    hidden = book.create_sheet("Alternativa")
    hidden.sheet_state = "hidden"
    book.save(path)
    book.close()
    pinned = RevisionInput(path.name, sha256(path.read_bytes()).hexdigest(), "previsión.xlsx")
    repo = budget_api.repository
    repo.revision.return_value = pinned
    snapshots = {}
    if has_contracted:
        snapshots["contracted"] = BudgetSnapshot(
            BudgetSourceRef(
                document_id=uuid4(), revision_id=uuid4(), file="contratado.xlsx", format="xlsx"
            ),
            [SourceLine("A.01", None, Decimal(100), "EUR", "Partidas", "B2", "Partidas!B2")],
        )

    async def persist(role, snapshot: BudgetSnapshot, actor):
        assert role == "forecast"
        assert actor == budget_api.user.id
        assert snapshot.source.revision_id == budget_api.selection.revision_id
        assert snapshot.source.document_id == budget_api.selection.document_id
        assert snapshot.source.file == "previsión.xlsx"
        assert [(x.item_code, str(x.amount)) for x in snapshot.lines] == [("A.01", "120")]
        snapshots[role] = snapshot

    repo.replace.side_effect = persist
    repo.snapshots.return_value = snapshots
    selection = await budget_api.choose_forecast()
    assert selection.status_code == 200, selection.text
    repo.revision.assert_awaited_once_with(budget_api.selection)
    assert not path.exists(), "the temporary download copy must be removed"
    summary = await budget_api.client.get(budget_api.url())
    assert summary.status_code == 200
    assert summary.json() == selection.json()
    payload = summary.json()
    assert (payload["status"], payload["reason"]) == (status, reason)
    assert payload["reason_text"] and payload["deviation"] is None
    assert payload["top_deviations"] == []
    assert payload["forecast"]["total"] is None
    assert payload["forecast"]["totals_by_currency"] == [{"amount": "120", "currency": "EUR"}]
    assert [(e["scope"], e["locator"], e["reason"]) for e in payload["forecast"]["exclusions"]] == [
        ("row", "Partidas!B3", "unverified_xlsx_cell"),
        ("sheet", "Alternativa", "hidden_sheet"),
    ]


@pytest.mark.parametrize(
    ("file_present", "key", "filename", "reason"),
    [
        (False, "missing.xlsx", "falta.xlsx", "budget_source_blob_unavailable"),
        (True, "changed.xlsx", "cambiado.xlsx", "budget_source_hash_mismatch"),
        (False, "document.pdf", "documento.pdf", "unsupported_budget_source_format"),
        (False, "unknown.xlsx", " ", "budget_revision_filename_unavailable"),
    ],
)
@pytest.mark.asyncio
async def test_unusable_pinned_sources_do_not_replace_selection(
    budget_api, tmp_path, file_present, key, filename, reason
):
    path = tmp_path / key
    if file_present:
        path.write_bytes(b"bytes different from the pinned revision")
    original_hash = sha256(b"pinned bytes").hexdigest()
    repo = budget_api.repository
    repo.revision.return_value = RevisionInput(key, original_hash, filename)
    response = await budget_api.choose_forecast()
    assert response.status_code == 409 and response.json()["detail"]["code"] == reason
    repo.replace.assert_not_awaited()
    repo.snapshots.assert_not_awaited()
    assert not path.exists()


@pytest.mark.asyncio
async def test_project_and_revision_must_be_in_scope_before_any_write(budget_api):
    repo = budget_api.repository
    repo.project_exists.return_value = False
    assert (await budget_api.client.get(budget_api.url())).status_code == 404
    assert (await budget_api.choose_forecast()).status_code == 404
    repo.revision.assert_not_awaited()
    repo.project_exists.return_value = True
    repo.revision.return_value = None
    assert (await budget_api.choose_forecast()).status_code == 404
    repo.replace.assert_not_awaited()
    repo.snapshots.assert_not_awaited()


@pytest.mark.asyncio
async def test_read_only_member_cannot_select_budget_source(budget_api):
    budget_api.user.role = UserRole.VIEWER
    response = await budget_api.choose_forecast()
    assert response.status_code == 403
    budget_api.repository.project_exists.assert_not_awaited()
    budget_api.repository.replace.assert_not_awaited()
