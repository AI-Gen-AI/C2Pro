"""B1 auto-accept (ADR-034 Enmienda 1) seen through the real alerts listing on PostgreSQL.

Synthetic data only. The per-document summary of ``GET /alerts/projects/{id}``
must keep publishing counts and coverage once non-gated findings were
accepted by C2Pro and a trusted projection exists.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, update

from src.alerts.adapters.http import router as alert_routes
from src.analysis.adapters.persistence.models import DocumentArtifactORM
from src.analysis.application import selective_review as service
from src.analysis.domain.trust import TrustState
from src.core import database, security
from src.core.auth.dependencies import get_current_user
from src.core.auth.models import Tenant, User, UserRole
from src.core.processing_authority import ProcessingAuthority, ProcessingStage, bound_authority
from src.documents.adapters.persistence.models import DocumentProcessingOperationORM
from src.temporal.adapters.persistence.models import DocumentRevisionORM
from tests.modules.integration.grants_world import apply_grants_schema
from tests.modules.integration.test_p0b_crash_safe_resume_recovery import (
    _seed,
    independent_sessions,  # noqa: F401 - pytest fixture discovery
)
from tests.unit.analysis.test_b1_selective_review import _risk

pytestmark = pytest.mark.asyncio

PAGES = 74


@pytest.fixture
async def auto_world(db, test_user, independent_sessions, monkeypatch):
    monkeypatch.setenv("C2PRO_SELECTIVE_REVIEW", "1")
    monkeypatch.setenv("C2PRO_N4_ENGINE", "review_global_v1")
    monkeypatch.setenv("C2PRO_AUTO_ACCEPT_NON_GATED", "1")
    monkeypatch.setattr(service, "get_session_with_tenant", independent_sessions)
    monkeypatch.setattr(service, "dispatch_projection", AsyncMock())
    await apply_grants_schema(db)
    tenant = await db.get(Tenant, test_user.tenant_id)
    await db.refresh(tenant)
    reviewer = User(
        id=uuid4(),
        tenant_id=tenant.id,
        email=f"b1-auto-{uuid4().hex}@example.invalid",
        role=UserRole.USER,
        is_active=True,
        is_verified=True,
        first_name="B1",
        last_name="Auto",
    )
    db.add(reviewer)
    await db.commit()
    document = await _seed(db, tenant)
    operation = (
        await db.execute(
            select(DocumentProcessingOperationORM).where(
                DocumentProcessingOperationORM.document_id == document.id,
                DocumentProcessingOperationORM.tenant_id == tenant.id,
            )
        )
    ).scalar_one()
    authority = ProcessingAuthority(
        tenant_id=tenant.id,
        document_id=document.id,
        revision_id=operation.revision_id,
        generation=operation.generation,
        stage=ProcessingStage.ANALYSIS,
        attempt_id=operation.attempt_id,
        owner_token=operation.owner_token,
        fencing_token=operation.fencing_token,
    )
    await db.commit()
    run = str(uuid4())
    state = {
        "tenant_id": str(tenant.id),
        "project_id": str(document.project_id),
        "document_id": str(document.id),
        "document_revision_id": str(operation.revision_id),
        "doc_type": "contract",
        "n4_incremental_run_id": run,
        "n4_review_diagnostics": {
            "engine": "review_global_v1",
            "run_id": run,
            "complete": True,
            "diagnostics": {
                "page_count": PAGES,
                "section_coverage": [{"page_start": 1, "page_end": PAGES, "status": "EXAMINED"}],
                "control_coverage": [
                    ["EPC-01", "CONFORME"],
                    ["EPC-02", "CON_RIESGO"],
                    ["EPC-03", "AUSENTE"],
                ],
            },
        },
        "extracted_risks": [_risk(n) for n in range(38)],
    }
    with bound_authority(authority):
        result = await service.persist_provisional_run(state)
    assert result["auto_accepted_count"] == 32
    return SimpleNamespace(
        tenant_id=tenant.id,
        reviewer=reviewer,
        doc=document.id,
        project=document.project_id,
        revision=operation.revision_id,
    )


async def test_listing_keeps_summary_counts_and_coverage_after_auto_accept(
    auto_world, independent_sessions
):
    w = auto_world
    async with independent_sessions(w.tenant_id) as session:
        states = {
            (row.trust_state, row.lifecycle_status)
            for row in (
                await session.scalars(
                    select(DocumentArtifactORM).where(DocumentArtifactORM.document_id == w.doc)
                )
            )
        }
    assert (TrustState.PROPOSED.value, "active") in states
    assert (TrustState.TRUSTED.value, "active") in states

    app = FastAPI()
    app.include_router(alert_routes.router)

    async def session_dependency():
        async with independent_sessions(w.tenant_id) as session:
            yield session

    app.dependency_overrides[database.get_session] = session_dependency
    app.dependency_overrides[get_current_user] = lambda: w.reviewer
    app.dependency_overrides[security.get_current_tenant_id] = lambda: w.tenant_id
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get(f"/alerts/projects/{w.project}")
    assert response.status_code == 200, response.text
    listing = response.json()
    [summary] = listing["selective_reviews"]
    assert summary["document_id"] == str(w.doc) and summary["document_revision_id"] == str(
        w.revision
    )
    assert summary["counts"] == {
        "confirmed_human": 0,
        "accepted_auto": 32,
        "dismissed": 0,
        "pending_decision": 6,
    }
    assert summary["coverage_status"] == "COMPLETE" and summary["page_count"] == PAGES
    accepted = [a for a in listing["items"] if a.get("acceptance_source") == "AUTO_C2PRO"]
    assert len(listing["items"]) == 38 and len(accepted) == 32


async def test_listing_after_a_second_revision_run_publishes_only_the_latest_candidate(
    auto_world, independent_sessions, db
):
    w = auto_world
    rev2, run2 = uuid4(), str(uuid4())
    async with independent_sessions(w.tenant_id) as session:
        op = (
            await session.execute(
                select(DocumentProcessingOperationORM).where(
                    DocumentProcessingOperationORM.document_id == w.doc
                )
            )
        ).scalar_one()
        await session.execute(
            update(DocumentRevisionORM)
            .where(DocumentRevisionORM.revision_id == w.revision)
            .values(valid_to=datetime.now(UTC).replace(tzinfo=None))
        )
        session.add(
            DocumentRevisionORM(
                revision_id=rev2,
                document_id=w.doc,
                project_id=w.project,
                tenant_id=w.tenant_id,
                rev_no=2,
                blob_hash="c" * 64,
                blob_key=f"scratch/{rev2}",
            )
        )
        await session.flush()
        op.revision_id = rev2
        authority = ProcessingAuthority(
            tenant_id=w.tenant_id,
            document_id=w.doc,
            revision_id=rev2,
            generation=op.generation,
            stage=ProcessingStage.ANALYSIS,
            attempt_id=op.attempt_id,
            owner_token=op.owner_token,
            fencing_token=op.fencing_token,
        )
        await session.commit()
    state = {
        "tenant_id": str(w.tenant_id),
        "project_id": str(w.project),
        "document_id": str(w.doc),
        "document_revision_id": str(rev2),
        "doc_type": "contract",
        "n4_incremental_run_id": run2,
        "n4_review_diagnostics": {
            "engine": "review_global_v1",
            "run_id": run2,
            "complete": True,
            "diagnostics": {
                "page_count": PAGES,
                "section_coverage": [{"page_start": 1, "page_end": PAGES, "status": "EXAMINED"}],
                "control_coverage": [["EPC-01", "CONFORME"]],
            },
        },
        "extracted_risks": [_risk(n) for n in range(33)],
    }
    with bound_authority(authority):
        result = await service.persist_provisional_run(state)
    assert result["auto_accepted_count"] == 27
    app = FastAPI()
    app.include_router(alert_routes.router)

    async def session_dependency():
        async with independent_sessions(w.tenant_id) as session:
            yield session

    app.dependency_overrides[database.get_session] = session_dependency
    app.dependency_overrides[get_current_user] = lambda: w.reviewer
    app.dependency_overrides[security.get_current_tenant_id] = lambda: w.tenant_id
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get(f"/alerts/projects/{w.project}")
    listing = response.json()
    [summary] = listing["selective_reviews"]
    assert summary["document_revision_id"] == str(rev2) and summary["finding_count"] == 33
    assert summary["counts"]["accepted_auto"] == 27 and summary["counts"]["pending_decision"] == 6
    assert summary["coverage_status"] == "COMPLETE"
    assert len(listing["items"]) == 38 + 33
