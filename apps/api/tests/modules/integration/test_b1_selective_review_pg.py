"""ADR-034: independent PostgreSQL transactions, without provider calls."""
from __future__ import annotations

import asyncio
from uuid import uuid4

import pytest
from sqlalchemy import select

from src.analysis.adapters.persistence.models import Alert, DocumentArtifactORM
from src.analysis.application import selective_review as service
from src.analysis.domain.selective_review import KEY, candidate_binding, risk_hash
from src.analysis.domain.trust import TrustState, artifact_digest
from src.core.auth.models import Tenant
from src.core.processing_authority import ProcessingAuthority, ProcessingStage, bound_authority
from src.documents.adapters.persistence.models import DocumentProcessingOperationORM
from src.modules.hitl.adapters.persistence.models import ReviewItemORM
from src.temporal.adapters.persistence.models import ProjectEventORM
from tests.modules.integration.test_p0b_crash_safe_resume_recovery import (
    _seed,
)
from tests.unit.analysis.test_b1_selective_review import _risk

pytestmark = pytest.mark.asyncio


async def test_two_independent_confirmation_transactions_keep_both_findings(
    db, test_user, independent_sessions, monkeypatch,
):
    tenant_id, actor = test_user.tenant_id, test_user.id
    tenant = await db.get(Tenant, tenant_id)
    document = await _seed(db, tenant)
    doc, project = document.id, document.project_id
    operation = (await db.execute(select(DocumentProcessingOperationORM).where(
        DocumentProcessingOperationORM.document_id == doc,
        DocumentProcessingOperationORM.tenant_id == tenant_id,
    ))).scalar_one()
    revision = operation.revision_id
    authority = ProcessingAuthority(
        tenant_id=tenant_id, document_id=doc, revision_id=revision,
        generation=operation.generation, stage=ProcessingStage.ANALYSIS,
        attempt_id=operation.attempt_id, owner_token=operation.owner_token,
        fencing_token=operation.fencing_token,
    )
    await db.commit()
    monkeypatch.setenv("C2PRO_SELECTIVE_REVIEW", "1")
    monkeypatch.setenv("C2PRO_N4_ENGINE", "review_global_v1")
    monkeypatch.setattr(service, "get_session_with_tenant", independent_sessions)
    run = str(uuid4())
    state = {
        "tenant_id": str(tenant_id), "project_id": str(project),
        "document_id": str(doc), "document_revision_id": str(revision),
        "doc_type": "contract", "n4_incremental_run_id": run,
        "n4_review_diagnostics": {"engine": "review_global_v1", "run_id": run},
        "extracted_risks": [_risk(n) for n in range(38)],
    }
    with bound_authority(authority):
        result = await service.persist_provisional_run(state)
        assert result == await service.persist_provisional_run(state)
    async with independent_sessions(tenant_id) as session:
        candidate = (await session.execute(select(DocumentArtifactORM).where(
            DocumentArtifactORM.document_id == doc,
            DocumentArtifactORM.trust_state == TrustState.PROPOSED.value,
        ))).scalar_one()
        binding = candidate_binding(candidate)
        payload = candidate.payload
        review = (await session.execute(select(ReviewItemORM).where(
            ReviewItemORM.document_id == doc,
        ))).scalar_one()
        assert review.item_data["gate_count"] == 6
        review_id = review.id
        assert len((await session.scalars(select(Alert).where(Alert.project_id == project))).all()) == 38

    ready = asyncio.Barrier(2)

    async def confirm(n):
        async with independent_sessions(tenant_id) as session:
            await ready.wait()
            _, replayed = await service.decide_finding(
                session, tenant=tenant_id, project=project, binding=binding,
                ordinal=n, finding_hash=risk_hash(payload["extracted_risks"][n]),
                actor=actor, action="CONFIRMED", reason=None, review_row_id=review_id,
                expected_ledger_revision=0, idempotency_key=f"pg-b1-{n}",
            )
            assert not replayed

    await asyncio.gather(confirm(0), confirm(1))
    async with independent_sessions(tenant_id) as session:
        versions = (await session.scalars(select(DocumentArtifactORM).where(
            DocumentArtifactORM.document_id == doc,
            DocumentArtifactORM.trust_state == TrustState.TRUSTED.value,
        ).order_by(DocumentArtifactORM.artifact_version))).all()
        assert len(versions) == 2
        old, current = versions
        assert old.lifecycle_status == "superseded" and current.lifecycle_status == "active"
        assert len(old.payload["extracted_risks"]) == 1
        assert {r["title"] for r in current.payload["extracted_risks"]} == {
            "Synthetic finding 0", "Synthetic finding 1",
        }
        assert current.payload[KEY]["previous_binding"] == candidate_binding(old).as_json()
        assert {e["actor"] for e in current.payload[KEY]["confirmations"]} == {str(actor)}
        assert artifact_digest(payload) == binding.artifact_hash
        assert len((await session.scalars(select(ProjectEventORM).where(
            ProjectEventORM.project_id == project,
            ProjectEventORM.event_type == "selective_review.finding_decided",
        ))).all()) == 2
        await service.decide_finding(
            session, tenant=tenant_id, project=project, binding=binding,
            ordinal=2, finding_hash=risk_hash(payload["extracted_risks"][2]),
            actor=actor, action="DISMISSED", reason="Synthetic dismissal",
        )
    async with independent_sessions(tenant_id) as session:
        current = (await session.execute(select(DocumentArtifactORM).where(
            DocumentArtifactORM.document_id == doc,
            DocumentArtifactORM.trust_state == TrustState.TRUSTED.value,
            DocumentArtifactORM.lifecycle_status == "active",
        ))).scalar_one()
        assert len(current.payload["extracted_risks"]) == 2
        assert len(current.payload[KEY]["confirmations"]) == 2
