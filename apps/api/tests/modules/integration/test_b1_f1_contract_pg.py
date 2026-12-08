"""B1/F1 wire contract through actual FastAPI routes and PostgreSQL."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from src.alerts.adapters.http import router as alert_routes
from src.analysis.adapters.persistence.models import DocumentArtifactORM
from src.analysis.application import selective_review as service
from src.analysis.domain.selective_review import alert_id
from src.analysis.domain.trust import TrustState
from src.core import database, security
from src.core.auth.dependencies import get_current_user
from src.core.processing_authority import ProcessingAuthority, ProcessingStage, bound_authority
from src.core.tasks import project_graph_tasks
from src.documents.adapters.persistence.models import DocumentORM, DocumentProcessingOperationORM
from src.modules.hitl.adapters.http import finding_decision_router
from src.modules.hitl.adapters.http import router as hitl_routes
from src.temporal.adapters.persistence.models import DocumentRevisionORM, ProjectEventORM
from tests.modules.integration.test_b1_selective_review_pg import b1_world  # noqa: F401
from tests.modules.integration.test_p0b_crash_safe_resume_recovery import (
    independent_sessions,  # noqa: F401
)

pytestmark = pytest.mark.asyncio


async def test_b1_f1_serialized_http_contract_and_single_decision_route(
    b1_world, independent_sessions, db, monkeypatch,
):
    """Actual JSON responses from two real persisted synthetic B1 runs."""
    w = b1_world
    # Second candidate in the same project: zero findings, no HITL, a
    # different coverage matrix. The listing must preserve both identities.
    doc2, rev2, run2 = uuid4(), uuid4(), uuid4()
    operation = ProcessingAuthority(
        tenant_id=w.tenant_id, document_id=doc2, revision_id=rev2,
        generation=1, stage=ProcessingStage.ANALYSIS, attempt_id=uuid4(),
        owner_token=uuid4(), fencing_token=1,
    )
    db.add(DocumentORM(
        id=doc2, tenant_id=w.tenant_id, project_id=w.project,
        document_type="contract", filename="synthetic-empty.pdf",
        upload_status="parsed_pending_analysis",
    ))
    await db.flush()
    db.add(DocumentRevisionORM(
        revision_id=rev2, document_id=doc2, project_id=w.project,
        tenant_id=w.tenant_id, rev_no=1, blob_hash="b" * 64,
        blob_key=f"b1-contract-fixture/{doc2}",
    ))
    await db.flush()
    db.add(DocumentProcessingOperationORM(
        document_id=doc2, tenant_id=w.tenant_id, revision_id=rev2,
        generation=operation.generation, stage="ANALYSIS", phase="RUNNING",
        attempt_id=operation.attempt_id, owner_token=operation.owner_token,
        fencing_token=operation.fencing_token,
        lease_expires_at=datetime.now(UTC).replace(tzinfo=None) + timedelta(hours=1),
    ))
    await db.commit()
    with bound_authority(operation):
        completed = await service.persist_provisional_run({
            "tenant_id": str(w.tenant_id), "project_id": str(w.project),
            "document_id": str(doc2), "document_revision_id": str(rev2),
            "doc_type": "contract", "n4_incremental_run_id": str(run2),
            "n4_review_diagnostics": {"engine": "review_global_v1", "run_id": str(run2),
                "diagnostics": {"control_coverage": [["EPC-01", "AUSENTE"]]}},
            "extracted_risks": [],
        })
        assert completed["human_approval_required"] is False

    # Only external auth/session setup and task dispatch are replaced.
    # Production routers, repositories and serializers execute on PostgreSQL.
    app = FastAPI()
    app.include_router(alert_routes.router)
    app.include_router(hitl_routes.router)
    app.include_router(finding_decision_router.router)

    async def session_dependency():
        async with independent_sessions(w.tenant_id) as session:
            yield session

    app.dependency_overrides[database.get_session] = session_dependency
    app.dependency_overrides[finding_decision_router.get_finding_session] = session_dependency
    app.dependency_overrides[get_current_user] = lambda: w.reviewer
    app.dependency_overrides[security.get_current_tenant_id] = lambda: w.tenant_id
    app.dependency_overrides[security.get_current_user_id_with_bearer] = lambda: w.actor
    dispatch = AsyncMock()
    monkeypatch.setattr(project_graph_tasks, "enqueue_project_graph", dispatch)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/hitl/queue", params={"project_id": str(w.project)})
        assert response.status_code == 200, response.text
        [queue_item] = response.json()["items"]
        row_id = queue_item["row_id"]
        assert queue_item["item_data"]["review_mode"] == "SELECTIVE_PER_FINDING"
        assert queue_item["resumable"] is False
        assert queue_item["item_data"]["gate_count"] == 6

        response = await client.get(f"/alerts/projects/{w.project}")
        assert response.status_code == 200, response.text
        listing = response.json()
        assert len(listing["items"]) == 38
        summaries = listing["selective_reviews"]
        assert len(summaries) == 2
        by_pair = {(s["document_id"], s["document_revision_id"]): s for s in summaries}
        assert set(by_pair) == {(str(w.doc), str(w.revision)), (str(doc2), str(rev2))}
        main, empty = by_pair[(str(w.doc), str(w.revision))], by_pair[(str(doc2), str(rev2))]
        assert main["finding_count"] == 38 and empty["finding_count"] == 0
        assert len(main["control_coverage"]) == len(empty["control_coverage"]) == 20
        assert [r["status"] for r in main["control_coverage"][:4]] == [
            "CUBIERTO", "CON_RIESGO", "AUSENTE", "NO_EVALUADO",
        ]
        assert empty["control_coverage"][0]["status"] == "AUSENTE"

        response = await client.get(f"/hitl/reviews/{row_id}/findings")
        assert response.status_code == 200, response.text
        view = response.json()
        assert view["document_revision_id"] == str(w.revision)
        assert view["decision_scope"] == "PER_FINDING_TRUST_DECISION"
        assert len(view["findings"]) == 6
        alerts = {a["id"]: a for a in listing["items"]}
        gated_ids = set()
        for finding in view["findings"]:
            identity = finding["alert_id"]
            digest = finding["finding_hash"]
            gated_ids.add(identity)
            assert identity == str(alert_id(w.tenant_id, w.revision, digest))
            assert finding["source_item_id"] == f"risk-sha256:{digest}"
            assert alerts[identity]["alert_metadata"]["finding_hash"] == digest
            assert alerts[identity]["alert_metadata"]["hitl_review_row_id"] == row_id
            assert alerts[identity]["approval_status"] == "PENDING"
        assert len(gated_ids) == 6
        for identity, alert in alerts.items():
            meta = alert["alert_metadata"]
            assert identity == str(alert_id(w.tenant_id, w.revision, meta["finding_hash"]))
            assert meta["hitl_review_row_id"] == (row_id if identity in gated_ids else None)

        # The old S5 ledger POST is not a second decision path for B1.
        first, second = view["findings"][:2]
        legacy = {key: view[key] for key in (
            "artifact_id", "artifact_version", "artifact_hash", "document_revision_id",
            "generation", "fencing_token",
        )}
        legacy.update(source_item_id=first["source_item_id"], ordinal=first["ordinal"],
                      action="CONFIRMED", expected_ledger_revision=view["ledger_revision"],
                      idempotency_key="synthetic-b1-forbidden")
        response = await client.post(f"/hitl/reviews/{row_id}/findings/decisions", json=legacy)
        assert response.status_code == 409, response.text
        assert "SELECTIVE_DECISION_USE_ALERT_REVIEW" in response.text

        # Alertas and Revisión both use the same alert UUID and POST route.
        response = await client.post(f"/alerts/{first['alert_id']}/review", json={"decision": "approve"})
        assert response.status_code == 200, response.text
        assert response.json()["approval_status"] == "APPROVED"
        response = await client.post(f"/alerts/{second['alert_id']}/review",
                                     json={"decision": "reject", "comment": "Synthetic no procede"})
        assert response.status_code == 200, response.text
        assert response.json()["approval_status"] == "REJECTED"
        response = await client.post(f"/alerts/{first['alert_id']}/review", json={"decision": "approve"})
        assert response.status_code == 200, response.text
        response = await client.get(f"/hitl/reviews/{row_id}/findings")
        assert response.status_code == 200, response.text
        updated = response.json()["findings"]
        decisions = {f["alert_id"]: f["current"]["action"] for f in updated if f["current"] is not None}
        assert decisions == {first["alert_id"]: "CONFIRMED", second["alert_id"]: "DISMISSED"}
        assert dispatch.await_count == 1

    async with independent_sessions(w.tenant_id) as session:
        versions = (await session.scalars(select(DocumentArtifactORM).where(
            DocumentArtifactORM.document_id == w.doc,
            DocumentArtifactORM.trust_state == TrustState.TRUSTED.value,
        ))).all()
        assert len(versions) == 1
        assert len(versions[0].payload["extracted_risks"]) == 1
        assert len((await session.scalars(select(ProjectEventORM).where(
            ProjectEventORM.project_id == w.project,
            ProjectEventORM.event_type == "selective_review.finding_decided",
        ))).all()) == 2
