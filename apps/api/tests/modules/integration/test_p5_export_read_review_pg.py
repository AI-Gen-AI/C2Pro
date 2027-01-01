"""P5 uses S5's actual persisted project grants, not mere tenant membership."""

from __future__ import annotations

import io
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import fitz
import pytest
from docx import Document
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from src.alerts.adapters.http import router as alert_routes
from src.core.auth.dependencies import get_current_user
from src.documents.adapters.persistence.models import DocumentORM
from src.modules.hitl.adapters.persistence.project_review_grants import (
    ProjectReviewGrantRepository,
)
from src.modules.hitl.application.project_review_authorization import ProjectCapability
from src.projects.adapters.http.router import router as projects_router
from src.reporting.adapters.http import pilot_review_router
from src.reporting.application.build_pilot_review_report import CONTROLS
from tests.modules.integration.grants_world import build_world


@pytest.mark.asyncio
async def test_real_project_grants_gate_both_report_formats(db, test_session_factory, monkeypatch):
    world = await build_world(db, mode="enforce")
    doc, rev = uuid4(), uuid4()
    db.add(
        DocumentORM(
            id=doc,
            tenant_id=world.tenant_a,
            project_id=world.p1,
            filename="synthetic-review.pdf",
            document_type="contract",
        )
    )
    await db.commit()

    # B1 is a separate PR. Stub only the B1 listing response, not the
    # actual session, project/document lookup, grant repository or authorizer.
    snapshot = {
        "items": [],
        "total": 0,
        "selective_reviews": [
            {
                "document_id": str(doc),
                "document_revision_id": str(rev),
                "finding_count": 0,
                "control_coverage": [
                    {"epc_control_id": c, "status": "NO_EVALUADO"} for c in CONTROLS
                ],
            }
        ],
    }
    source = AsyncMock(return_value=SimpleNamespace(model_dump=lambda **_: snapshot))
    monkeypatch.setattr(alert_routes, "list_project_alerts", source)
    monkeypatch.setattr(pilot_review_router, "get_session_factory", lambda: test_session_factory)
    app = FastAPI()
    app.include_router(pilot_review_router.router, prefix="/projects")
    app.include_router(projects_router)
    actor = SimpleNamespace(tenant_id=world.tenant_a, id=world.reviewer_a)
    app.dependency_overrides[get_current_user] = lambda: actor
    grants = ProjectReviewGrantRepository(db)

    async def grant(project, user, capability):
        grant_id = await grants.grant(
            tenant_id=world.tenant_a,
            project_id=project,
            user_id=user,
            capability=capability,
            granted_by=world.admin_a,
            reason="synthetic P5 test",
        )
        await db.commit()
        return grant_id

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:

        async def download(fmt, project=world.p1):
            return await client.get(
                f"/projects/{project}/reports/review.{fmt}",
                params={"document_id": str(doc), "document_revision_id": str(rev)},
            )

        # Exercise the founder's existing project settings API on real storage.
        actor.id = world.admin_a
        project_url = f"/projects/{world.p1}"
        original = await client.get(project_url)
        assert original.status_code == 200 and original.json()["phase"] is None
        for phase in ("OFERTA", "NEGOCIACION", "EJECUCION", "FIRMADO"):
            updated = await client.put(project_url, json={"phase": phase})
            assert updated.status_code == 200
            assert updated.json()["phase"] == phase
            assert (await client.get(project_url)).json()["phase"] == phase
        await grant(world.p2, world.reviewer_a, ProjectCapability.READ_REVIEW)
        await grant(world.p1, world.approver_a, ProjectCapability.APPROVE_CANDIDATE)

        for fmt in ("pdf", "docx"):
            actor.id = world.reviewer_a
            assert (await download(fmt)).status_code == 404
            actor.id = world.approver_a
            assert (await download(fmt)).status_code == 403
            actor.id = world.admin_a
            assert (await download(fmt)).status_code == 404
            actor.id = world.user_b
            actor.tenant_id = world.tenant_b
            assert (await download(fmt)).status_code == 404
            actor.tenant_id = world.tenant_a
        source.assert_not_called()

        actor.id = world.reviewer_a
        read = await grant(world.p1, world.reviewer_a, ProjectCapability.READ_REVIEW)
        pdf = await download("pdf")
        word = await download("docx")
        assert pdf.status_code == word.status_code == 200
        assert pdf.headers["cache-control"] == word.headers["cache-control"] == "no-store"
        with fitz.open(stream=pdf.content, filetype="pdf") as parsed:
            assert "Fase: Firmado" in parsed[0].get_text()
        assert "Fase: Firmado" in [p.text for p in Document(io.BytesIO(word.content)).paragraphs]
        assert source.await_count == 2

        await grants.revoke(
            tenant_id=world.tenant_a,
            grant_id=read,
            revoked_by=world.admin_a,
            reason="synthetic revocation",
        )
        await db.commit()
        for fmt in ("pdf", "docx"):
            refused = await download(fmt)
            assert refused.status_code == 404
            assert "content-disposition" not in refused.headers
        assert source.await_count == 2
