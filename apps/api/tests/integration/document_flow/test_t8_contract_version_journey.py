"""Synthetic A → C through the HTTP API, real PDF worker, and PostgreSQL.

The existing offline HITL harness supplies a source-backed finding in place of
the external AI provider. The test captures transport calls, then invokes the
real ingestion / approved-evaluation consumers with their published identity.
It checks the comparison and authoritative contractual-deadline endpoint.
It does not exercise the B10 dimensions or the Plazos page.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import pytest
from fastapi import Depends
from sqlalchemy import text

from src.analysis.adapters.persistence.document_artifact_repository import (
    SqlAlchemyDocumentArtifactRepository,
)
from src.analysis.domain.contracts import DocumentArtifact, RiskItem
from src.analysis.domain.trust import TrustState
from src.coherence.application.approved_evaluation import (
    ApprovedRevision,
    latest_approval,
    load_outcome,
    run_evaluation,
)
from src.core.tasks import approved_evaluation as approved_evaluation_task
from src.core.tasks import ingestion_tasks
from src.documents.adapters.http import router as docs_router
from src.modules.hitl.adapters.checkpoint_service import CheckpointService
from src.modules.hitl.adapters.http.dependencies import (
    get_hitl_service,
    get_resume_workflow_use_case,
)
from src.modules.hitl.adapters.persistence.repository import SqlAlchemyReviewQueueRepository
from src.modules.hitl.application.resume_workflow_use_case import ResumeWorkflowUseCase
from src.temporal.adapters.http import router as temporal_router
from tests.integration.document_flow import test_758_checkpoint_lineage_authority_fence as lineage
from tests.integration.document_flow.test_758_checkpoint_lineage_authority_fence import (
    _clean_recovery_discovery_rows,  # noqa: F401
    real_saver,  # noqa: F401
)
from tests.integration.document_flow.test_contract_schedule_completion_flow import (
    worker,  # noqa: F401
)
from tests.integration.document_flow.test_s5_hitl_reject_and_differentiated_approval import (
    _apply_finding_ledger_schema,
    _build_graph_with_durable_persistence,
    _decide,
    _submission,
)
from tests.integration.document_flow.test_s5_project_review_authorization_pg import (
    APPROVE,
    FIND,
    READ,
    Actors,
)
from tests.modules.integration.grants_world import apply_grants_schema
from tests.modules.integration.test_p0b_crash_safe_resume_recovery import (
    independent_sessions,  # noqa: F401
)

FIXTURES = Path(__file__).resolve().parents[4] / "web/src/tests/e2e/test-data/pj01"


@pytest.mark.asyncio
async def test_approved_a_to_new_c_real_http_and_pg(
    app,
    client,
    db,
    worker,
    test_user,
    get_auth_headers,
    test_user_2,
    test_tenant_2,
    real_saver,
    independent_sessions,
    monkeypatch,
):
    monkeypatch.setenv("C2PRO_AI_MOCK", "1")
    monkeypatch.setattr(lineage, "_build_interrupting_graph", _build_graph_with_durable_persistence)
    monkeypatch.setattr(temporal_router, "get_session_with_tenant", independent_sessions)
    app.dependency_overrides[docs_router.get_storage_service] = lambda: worker
    await _apply_finding_ledger_schema(db)
    await apply_grants_schema(db)
    pending = []
    approval_jobs = []

    def capture_approval_job(*, kwargs, retry):
        assert retry is False
        approval_jobs.append(kwargs)

    monkeypatch.setattr(
        approved_evaluation_task.evaluate_approved_revision,
        "apply_async",
        capture_approval_job,
        raising=False,
    )

    def capture(document_id, revision_id, generation=None):
        pending.append((document_id, revision_id, generation))
        return "test-broker-delivery"

    monkeypatch.setattr(docs_router, "_enqueue_document_processing", capture)
    monkeypatch.setattr(
        "src.documents.application.reupload_document_use_case._enqueue_document_processing", capture
    )
    headers = get_auth_headers(user=test_user)

    async def request(method, url, code=200, **kwargs):
        response = await client.request(
            method, "/api/v1" + url, headers=kwargs.pop("headers", headers), **kwargs
        )
        assert response.status_code == code, response.text
        return response.json()

    project_id = UUID(
        (
            await request(
                "POST",
                "/projects",
                201,
                json={"name": "Synthetic A-C", "project_type": "construction"},
            )
        )["id"]
    )
    project = f"/projects/{project_id}"
    tenant_id = test_user.tenant_id
    actors = Actors(db, SimpleNamespace(tenant_id=tenant_id, project_id=project_id))
    await actors.mode("enforce")
    await actors.grant(test_user, READ, FIND, APPROVE)
    saver, register = real_saver
    base = await request(
        "POST",
        project + "/documents",
        202,
        files={
            "file": (
                "contract-a.pdf",
                (FIXTURES / "contract-a.pdf").read_bytes(),
                "application/pdf",
            )
        },
        data={"document_type": "contract"},
    )
    document_id = UUID(base["id"])
    document = f"/documents/{document_id}"

    async def consume(revision_number, risk_quote):
        assert len(pending) == 1
        doc, revision, generation = pending.pop()
        assert doc == document_id and revision is not None and generation is not None
        result = await ingestion_tasks._process(doc, revision, generation=generation)
        assert result["status"] == "success", result
        graph = lineage._RealGraphWorker(str(revision_number), saver, register)
        analyzed = await ingestion_tasks._run_document_analysis(
            tenant_id=tenant_id, document_id=doc, orchestrator=graph
        )
        assert analyzed["status"] == "waiting_for_review", analyzed
        await db.commit()
        [review] = [
            item for item in await lineage._review(db, doc) if item.thread_id == graph.thread_id
        ]
        # Existing offline HITL harness: supply a source-backed synthetic provider result.
        async with independent_sessions(tenant_id) as session:
            await SqlAlchemyDocumentArtifactRepository(session).save(
                DocumentArtifact(
                    document_id=str(doc),
                    document_revision_id=str(revision),
                    doc_type="contract",
                    extracted_risks=[
                        RiskItem(
                            title="Completion commitment",
                            description=risk_quote,
                            category="TIME",
                            source_quote=risk_quote,
                            source_quote_status="VERIFIED",
                        )
                    ],
                ),
                project_id=project_id,
                tenant_id=tenant_id,
                trust_state=TrustState.PROPOSED,
                review_thread_id=str(review.thread_id),
            )
        artifact = (
            await db.execute(
                text(
                    "SELECT artifact_id, artifact_version, artifact_hash, payload FROM document_artifacts WHERE document_id = :d AND trust_state = 'proposed'"
                ),
                {"d": doc},
            )
        ).one()
        w = SimpleNamespace(
            tenant_id=tenant_id,
            project_id=project_id,
            document_id=doc,
            revision_id=revision,
            review_row_id=review.id,
            review_item_id=review.item_id,
            artifact_id=artifact.artifact_id,
            artifact_version=artifact.artifact_version,
            artifact_hash=artifact.artifact_hash,
            generation=generation,
            fencing_token=(
                await db.execute(
                    text(
                        "SELECT fencing_token FROM document_processing_operations WHERE document_id = :d"
                    ),
                    {"d": doc},
                )
            ).scalar_one(),
            risks=artifact.payload["extracted_risks"],
            saver=saver,
            app=graph.app,
            sessions=independent_sessions,
        )
        await db.commit()
        return w

    async def decide(w):
        async def request_db():
            async with independent_sessions(tenant_id) as session:
                yield session

        async def hitl(d=Depends(request_db)):
            return SimpleNamespace(
                review_queue_repo=SqlAlchemyReviewQueueRepository(session=d, tenant_id=tenant_id)
            )

        async def resume(d=Depends(request_db)):
            return ResumeWorkflowUseCase(
                review_queue_repo=SqlAlchemyReviewQueueRepository(session=d, tenant_id=tenant_id),
                checkpoint_service=CheckpointService(checkpointer=saver),
                graph_app=w.app,
                claim_session_factory=w.sessions,
            )

        app.dependency_overrides[get_hitl_service] = hitl
        app.dependency_overrides[get_resume_workflow_use_case] = resume
        await _decide(w, test_user, _submission(w, ordinal=0, expected=0))
        result = await request(
            "POST", f"/hitl/queue/{w.review_item_id}/approve", json={"row_id": str(w.review_row_id)}
        )
        assert result["current_status"].lower() == "approved", result

    async def verify_a17(w):
        assert len(approval_jobs) == 1, approval_jobs
        approval = ApprovedRevision(w.revision_id, w.artifact_id)
        assert approval_jobs.pop() == {
            "project_id": str(project_id),
            "tenant_id": str(tenant_id),
            "approved_revision_id": str(approval.revision_id),
            "artifact_id": str(approval.artifact_id),
        }
        async with independent_sessions(tenant_id) as session:
            assert await latest_approval(session, project_id, tenant_id) == approval
            assert await run_evaluation(session, project_id, tenant_id, approval) == "completed"
        async with independent_sessions(tenant_id) as session:
            scored, withheld = await load_outcome(session, project_id, tenant_id, approval)
            assert (scored is None) != (withheld is None)

    async def check_deadlines(approved, expected_date, expected_quote_date):
        rows = (await request("GET", project + "/deadlines"))["items"]
        dated = [row for row in rows if row["due_date"] is not None]
        assert len(dated) == 1, rows
        [completion] = dated
        assert completion["due_date"] == expected_date
        assert all(
            row["evidence"]["revision_id"] == str(approved.revision_id)
            and row["evidence"]["document_id"] == str(document_id)
            for row in rows
        )
        evidence = completion["evidence"]
        assert evidence["page"] == evidence["page_end"] == 1
        assert f"Practical Completion no later than {expected_quote_date}" in evidence["quote"]
        assert any(
            row["due_date"] is None
            and row["severity"] is None
            and row["unresolved_reason"] == "relative_to_event"
            and "structural milestone" in row["evidence"]["quote"]
            for row in rows
        ), rows
        return completion["id"]

    a = await consume(1, "31/12/2025")
    assert not approval_jobs
    assert (await request("GET", project + "/deadlines"))["items"] == []
    await decide(a)
    deadline_a = await check_deadlines(a, "2025-12-31", "31/12/2025")
    await verify_a17(a)
    revisions = await request("GET", document + "/revisions")
    assert [(r["rev_no"], r["trust_state"], r["is_current"]) for r in revisions] == [
        (1, "trusted", True)
    ], revisions
    assert not any(
        x["event_type"] == "revision.changed"
        for x in (await request("GET", project + "/timeline"))["items"]
    )
    updated = await request(
        "PATCH",
        document + "/file",
        files={
            "file": (
                "contract-c.pdf",
                (FIXTURES / "contract-c.pdf").read_bytes(),
                "application/pdf",
            )
        },
    )
    assert updated["id"] == str(document_id) and updated["version"] == 2, updated
    c = await consume(2, "30/04/2026")
    revisions = await request("GET", document + "/revisions")
    assert [(r["rev_no"], r["trust_state"], r["is_current"]) for r in revisions] == [
        (1, "trusted", True),
        (2, "proposed", False),
    ], revisions
    [event] = [
        x
        for x in (await request("GET", project + "/timeline"))["items"]
        if x["event_type"] == "revision.changed"
    ]
    detail_url = project + document + f"/changes/{c.revision_id}"
    details = await request("GET", detail_url)
    assert len(details["evidence_refs"]) == 6, details["evidence_refs"]
    assert details["event_id"] == event["event_id"]
    assert details["revision_status"]["trust_state"] == "proposed"
    assert details["revision_status"]["is_current"] is False
    assert details["change_cause"] == "BUSINESS_STATE_CHANGED"
    assert details["provenance"]["source_revision_id"] == str(a.revision_id)
    assert details["provenance"]["target_revision_id"] == str(c.revision_id)
    changes = {str(x["anchor"]): x for x in details["changes"]}
    assert len(details["changes"]) == 4
    assert sorted(changes) == ["2", "3", "5", "7"]
    for anchor, before, after in [
        ("2", "2,400,000.00 EUR", "2,850,000.00 EUR"),
        ("3", "31/12/2025", "30/04/2026"),
        ("5", "QUALITY PLAN", None),
        ("7", None, "ARCHAEOLOGICAL DISCOVERIES"),
    ]:
        change = changes[anchor]
        assert change["change_type"] == (
            "modified" if before and after else "removed" if before else "added"
        )
        for side, snippet in [("before", before), ("after", after)]:
            if snippet:
                assert snippet in change[side]["full_text"], change
                evidence = change[side]["extracted_entities"]["evidence_location"]
                assert evidence["page_number"] == 1
                assert evidence["revision_id"] == str(
                    a.revision_id if side == "before" else c.revision_id
                )
            else:
                assert change[side] is None, change
    assert not approval_jobs
    async with independent_sessions(tenant_id) as session:
        assert await latest_approval(session, project_id, tenant_id) == ApprovedRevision(
            a.revision_id, a.artifact_id
        )
    assert await check_deadlines(a, "2025-12-31", "31/12/2025") == deadline_a
    await decide(c)
    assert await check_deadlines(c, "2026-04-30", "30/04/2026") != deadline_a
    await verify_a17(c)
    async with independent_sessions(tenant_id) as session:
        assert (
            await run_evaluation(
                session, project_id, tenant_id, ApprovedRevision(a.revision_id, a.artifact_id)
            )
            == "superseded"
        )
    revisions = await request("GET", document + "/revisions")
    assert [(r["rev_no"], r["trust_state"], r["is_current"]) for r in revisions] == [
        (1, "trusted", False),
        (2, "trusted", True),
    ], revisions
    approved_detail = await request("GET", detail_url)
    assert approved_detail["event_id"] == details["event_id"]
    assert approved_detail["changes"] == details["changes"]
    assert approved_detail["revision_status"]["trust_state"] == "trusted"
    assert approved_detail["revision_status"]["is_current"] is True
    foreign_headers = get_auth_headers(user=test_user_2, tenant=test_tenant_2)
    await request("GET", detail_url, 404, headers=foreign_headers)
    await request("GET", project + "/deadlines", 404, headers=foreign_headers)
