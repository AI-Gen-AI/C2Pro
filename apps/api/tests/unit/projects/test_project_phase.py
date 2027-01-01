"""Contractual phase is independent of status; no inferred legacy value."""

from __future__ import annotations

import importlib.util
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError
from sqlalchemy import CheckConstraint

from src.core.auth.dependencies import get_current_user
from src.core.auth.models import UserRole
from src.projects.adapters.http import router as project_routes
from src.projects.adapters.persistence.models import ProjectORM
from src.projects.adapters.persistence.project_repository import SQLAlchemyProjectRepository
from src.projects.application import dtos
from src.projects.domain.models import ProjectPhase, ProjectStatus

TENANT = UUID(int=1)
USER = UUID(int=2)
VALUES = {
    "OFERTA": "Licitación/oferta",
    "NEGOCIACION": "Negociación pre-firma",
    "FIRMADO": "Firmado",
    "EJECUCION": "Ejecución",
}


@pytest.mark.parametrize("value,label", VALUES.items())
def test_phase_vocabulary(value, label):
    phase = ProjectPhase(value)
    assert phase.label_es == label
    assert project_routes.ProjectCreateRequest(name="Synthetic", phase=value).phase == phase
    assert project_routes.ProjectUpdateRequest(phase=value).phase == phase
    assert dtos.ProjectCreateRequest(name="Synthetic", phase=value).phase == phase
    assert dtos.ProjectUpdateRequest(phase=value).phase == phase


def test_invalid_phase_rejected_and_legacy_optional():
    for model, kwargs in [
        (project_routes.ProjectCreateRequest, {"name": "Synthetic"}),
        (project_routes.ProjectUpdateRequest, {}),
        (dtos.ProjectCreateRequest, {"name": "Synthetic"}),
        (dtos.ProjectUpdateRequest, {}),
    ]:
        assert model(**kwargs).phase is None
        with pytest.raises(ValidationError):
            model(**kwargs, phase="active")
    assert {p.value for p in ProjectPhase} == set(VALUES)
    assert {p.value for p in ProjectStatus}.isdisjoint(VALUES)


def test_migration_mirror_and_orm_constraint():
    root = Path(__file__).resolve().parents[5]
    migration = root / "apps/api/alembic/versions/20261208_0002_project_phase.py"
    spec = importlib.util.spec_from_file_location(migration.stem, migration)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert (module.revision, module.down_revision) == ("20261208_0002", "20261208_0001")
    assert (
        root / "supabase/migrations" / module.SUPABASE_MIRROR
    ).read_text() == module.supabase_sql()
    assert ProjectORM.__table__.c.project_phase.nullable
    constraint = next(
        c
        for c in ProjectORM.__table__.constraints
        if isinstance(c, CheckConstraint) and c.name == "ck_projects_project_phase"
    )
    for value in VALUES:
        assert f"'{value}'" in str(constraint.sqltext)
        assert f"'{value}'" in module.UPGRADE_STATEMENTS[1]
    assert "project_phase IS NULL" in str(constraint.sqltext)


@pytest.mark.asyncio
async def test_phase_persisted_through_project_http_create_get_patch_put_and_list(monkeypatch):
    projects = {}
    session = MagicMock()

    def add(project):
        project.created_at = project.updated_at = datetime.now(UTC)
        projects[project.id] = project

    session.add.side_effect = add
    session.commit = AsyncMock()
    session.refresh = AsyncMock()

    async def get_project(_session, project_id, tenant_id):
        project = projects.get(project_id)
        return project if project and project.tenant_id == tenant_id else None

    def execute(query, params=None):
        if "set_config" in str(query):
            return SimpleNamespace()
        if "FROM documents" in str(query):
            return SimpleNamespace(scalars=lambda: SimpleNamespace(first=lambda: None))
        if "count(" in str(query).lower():
            return SimpleNamespace(scalar=lambda: len(projects))
        return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: list(projects.values())))

    session.execute = AsyncMock(side_effect=execute)

    @asynccontextmanager
    async def context(tenant):
        assert tenant == TENANT
        yield session

    monkeypatch.setattr(project_routes, "get_session_with_tenant", context)
    monkeypatch.setattr(project_routes, "_get_project_for_tenant", get_project)
    app = FastAPI()
    app.include_router(project_routes.router)
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        tenant_id=TENANT, id=USER, is_active=True, role=UserRole.ADMIN
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        invalid = await client.post("/projects", json={"name": "Synthetic", "phase": "active"})
        assert invalid.status_code == 422
        created = await client.post("/projects", json={"name": "Synthetic", "phase": "OFERTA"})
        assert created.status_code == 201
        body = created.json()
        assert body["phase"] == "OFERTA" and body["status"] == "draft"
        assert "project_phase" not in body
        url = f"/projects/{body['id']}"
        detail = await client.get(url)
        assert detail.json()["phase"] == "OFERTA"
        updated = await client.patch(
            url,
            headers={"If-Match": detail.headers["etag"]},
            json={"phase": "NEGOCIACION"},
        )
        assert updated.status_code == 200 and updated.json()["phase"] == "NEGOCIACION"
        signed = await client.put(url, json={"phase": "FIRMADO"})
        assert signed.status_code == 200 and signed.json()["phase"] == "FIRMADO"
        unchanged = await client.put(url, json={"name": "Synthetic updated"})
        assert unchanged.json()["phase"] == "FIRMADO"
        execution = await client.put(url, json={"phase": "EJECUCION"})
        assert execution.json()["status"] == "draft" and execution.json()["phase"] == "EJECUCION"
        listed = await client.get("/projects")
        assert listed.json()["items"][0]["phase"] == "EJECUCION"
        old = await client.post("/projects", json={"name": "Old client"})
        assert old.status_code == 201 and old.json()["phase"] is None
        old_url = f"/projects/{old.json()['id']}"
        assert (await client.put(old_url, json={"phase": "OFERTA"})).json()["phase"] == "OFERTA"
        assert (await client.put(old_url, json={"phase": None})).json()["phase"] is None
        assert (await client.get(f"/projects/{UUID(int=999)}")).status_code == 404
    orm = projects[UUID(body["id"])]
    repository = SQLAlchemyProjectRepository(session)
    entity = repository._to_entity(orm)
    assert entity.project_phase == ProjectPhase.EJECUCION
    assert repository._to_orm(entity).project_phase == "EJECUCION"


def test_phase_openapi_matches_live_router_in_both_staged_contracts():
    import json

    import yaml

    app = FastAPI()
    app.include_router(project_routes.router, prefix="/api/v1")
    live = app.openapi()["components"]["schemas"]
    root = Path(__file__).resolve().parents[5]
    contracts = (
        json.loads((root / "apps/web/schema/api.json").read_text()),
        yaml.safe_load((root / "docs/api/openapi.yaml").read_text()),
    )
    for contract in contracts:
        for name in (
            "ProjectCreateRequest",
            "ProjectUpdateRequest",
            "ProjectResponse",
            "ProjectQuickViewSummaryResponse",
            "ProjectPhase",
        ):
            assert contract["components"]["schemas"][name] == live[name]
