"""Three synthetic sources through the HTTP API, ingestion and snapshot workers, and PostgreSQL.

The existing offline HITL harness supplies a source-backed finding in place of
the external AI provider. The test captures transport calls, then invokes the
real ingestion / approved-evaluation consumers with their published identity.
Contract A → C drives the comparison and deadlines. Separate revisions of the
XLSX budget and CSV forecast drive the B10 cost and schedule dimensions only
after independent approval and a scheduled snapshot.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import pytest
from fastapi import Depends
from sqlalchemy import text

from src.analysis.adapters.http import structured_source_trust_router as structured_routes
from src.analysis.adapters.persistence.document_artifact_repository import (
    SqlAlchemyDocumentArtifactRepository,
)
from src.analysis.application import structured_source_trust as structured_service
from src.analysis.application.structured_source_trust import ImmutableStructuredSourceVerifier
from src.analysis.domain.contracts import DocumentArtifact, RiskItem
from src.analysis.domain.trust import TrustState
from src.coherence.application.approved_evaluation import (
    ApprovedRevision,
    latest_approval,
    load_outcome,
    run_evaluation,
)
from src.core.auth.models import User
from src.core.tasks import approved_evaluation as approved_evaluation_task
from src.core.tasks import ingestion_tasks, snapshot_tasks
from src.core.tenants.types import require_tenant_id
from src.documents.adapters.http import router as docs_router
from src.documents.adapters.parsers.excel_file_parser import ExcelFileParser
from src.health.adapters.b10_source_receipts import contract_receipt, read_health_source_receipts
from src.health.adapters.http import router as health_module
from src.modules.hitl.adapters.checkpoint_service import CheckpointService
from src.modules.hitl.adapters.http.dependencies import (
    get_hitl_service,
    get_resume_workflow_use_case,
)
from src.modules.hitl.adapters.persistence import resume_ownership
from src.modules.hitl.adapters.persistence.repository import SqlAlchemyReviewQueueRepository
from src.modules.hitl.application.resume_workflow_use_case import ResumeWorkflowUseCase
from src.temporal.adapters.http import router as temporal_router
from src.temporal.adapters.persistence.project_snapshot_repository import (
    SqlAlchemyProjectSnapshotRepository,
)
from src.temporal.application import project_snapshot_trigger
from src.temporal.application import snapshot_writer as worker_clock
from tests.integration.budget_forecast.test_budget_forecast_pg import workbook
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

REAL_SNAPSHOT_ENQUEUE = project_snapshot_trigger.enqueue_project_snapshot

FIXTURES = Path(__file__).resolve().parents[4] / "web/src/tests/e2e/test-data/pj01"

# Synthetic dates corresponding to the existing PJ01 A/C contract PDFs.
CUTOFFS = {
    "base_A": "2025-12-20T10:00:00Z",
    "presupuesto_A": "2025-12-21T10:00:00Z",
    "presupuesto_propuesto": "2025-12-22T10:00:00Z",
    "presupuesto_aprobado": "2025-12-23T10:00:00Z",
    "C_propuesta": "2025-12-24T10:00:00Z",
    "C_aprobada": "2025-12-25T10:00:00Z",
    "cronograma_propuesto": "2025-12-26T10:00:00Z",
    "cronograma_aprobado": "2025-12-27T10:00:00Z",
    "caducidad_prevision": "2025-12-28T10:00:00Z",
}
SCHEDULE_SOURCES = {
    "cronograma-base.csv": (
        "Hito,Cláusula PJ01 p.1,Fecha de referencia,Regla\r\n"
        "INICIO,3.1,2025-06-01,Obligación de inicio; enlace separado\r\n"
        "ESTRUCTURA,3.2,2025-09-29,120 días naturales desde el inicio documentado; no sustituye un vencimiento no resuelto\r\n"
        "FIN,3.1,2025-12-31,Practical Completion; la revisión contractual C no modifica este cronograma base\r\n"
    ),
    "cronograma-prevision.csv": (
        "Hito,Fecha,Dato,Documento/locator\r\n"
        "INICIO,2025-06-01,fecha real propuesta,acta-hitos fila INICIO\r\n"
        "ESTRUCTURA,2025-09-29,fecha real propuesta,acta-hitos fila ESTRUCTURA\r\n"
        "FIN,2026-01-15,fecha prevista fija en A y C,cronograma-prevision fila FIN\r\n"
    ),
}


@pytest.mark.asyncio
async def test_pj01_contract_approval_emits_scored_snapshot(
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
    monkeypatch.setattr(health_module, "get_session_with_tenant", independent_sessions)
    app.dependency_overrides[docs_router.get_storage_service] = lambda: worker

    class TestClock(datetime):
        current = datetime.fromisoformat(CUTOFFS["base_A"])

        @classmethod
        def now(cls, tz=None):
            value = cls.current
            return value.replace(tzinfo=None) if tz is None else value.astimezone(tz)

        @classmethod
        def move(cls, stage, tick=0):
            cls.current = datetime.fromisoformat(CUTOFFS[stage]) + timedelta(microseconds=tick)

    monkeypatch.setattr(health_module, "datetime", TestClock)
    monkeypatch.setattr(structured_service, "datetime", TestClock)
    monkeypatch.setattr(structured_routes, "get_session_with_tenant", independent_sessions)
    monkeypatch.setattr(
        structured_routes,
        "_verifier",
        lambda: ImmutableStructuredSourceVerifier(storage=worker, parser=ExcelFileParser()),
    )
    await _apply_finding_ledger_schema(db)
    await apply_grants_schema(db)
    await db.commit()
    pending = []
    approval_jobs = []
    snapshot_jobs = []

    def capture_snapshot_job(**kwargs):
        snapshot_jobs.append(kwargs)

    monkeypatch.setattr(snapshot_tasks.write_project_snapshot, "delay", capture_snapshot_job)
    monkeypatch.setattr(project_snapshot_trigger, "enqueue_project_snapshot", REAL_SNAPSHOT_ENQUEUE)
    monkeypatch.setattr(worker_clock, "_utcnow", TestClock.now)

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
    test_user.clerk_user_id = f"clerk_t8_requester_{test_user.id.hex}"
    await db.commit()
    await actors.grant(test_user, READ, FIND, APPROVE)
    reviewer = await actors.user(label="independent_source_approver")
    await actors.grant(reviewer, READ, APPROVE)
    reviewer_row = await db.get(User, reviewer.id)
    assert reviewer_row is not None and reviewer_row.id != test_user.id
    reviewer_headers = get_auth_headers(user=reviewer_row)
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

    async def decide(w, stage):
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
        TestClock.move(stage, tick=-20)
        finalization = str(resume_ownership._FINALIZE_REVIEW_SQL)
        assert finalization.count("approved_at = now()") == 1
        # Test-clock only. The actual resumable live HTTP workflow writes its own
        # authoritative timestamp once, directly in its normal transaction.
        test_sql = text(
            finalization.replace(
                "approved_at = now()", "approved_at = cast(:test_approved_clock as timestamp)"
            )
        )
        with monkeypatch.context() as local:
            local.setattr(
                resume_ownership,
                "_FINALIZE_REVIEW_SQL",
                test_sql.bindparams(test_approved_clock=TestClock.now()),
            )
            result = await request(
                "POST",
                f"/hitl/queue/{w.review_item_id}/approve",
                json={"row_id": str(w.review_row_id)},
            )
        assert result["current_status"].lower() == "approved", result
        async with independent_sessions(tenant_id) as session:
            row = (
                await session.execute(
                    text(
                        "SELECT approved_at, approved_by FROM review_items WHERE id=cast(:r as uuid)"
                    ),
                    {"r": w.review_row_id},
                )
            ).one()
            assert row.approved_at == TestClock.now() and row.approved_by, row
            receipt = await contract_receipt(
                session, tenant_id, project_id, w.revision_id, TestClock.now(UTC)
            )
            assert receipt is not None and receipt.revision_id == w.revision_id, (receipt, row)
            assert receipt.observed_at == TestClock.now(UTC)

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

    async def propose_source_revision(doc, revision, purpose, health_use):
        data = {
            "idempotency_key": f"pj01-candidate-{purpose}",
            "reason": "Revisión sintética de la fuente exacta",
            "health_use": health_use,
        }
        pending_source = await request(
            "POST",
            f"/documents/{doc}/revisions/{revision}/trust-candidate",
            201,
            json=data,
        )
        assert pending_source["trust_state"] == "proposed"
        assert pending_source["revision_id"] == str(revision)
        return pending_source

    async def approve_source_proposal(pending_source, purpose):
        identifiers = {
            name: pending_source[name]
            for name in ("review_row_id", "artifact_id", "artifact_version", "artifact_hash")
        }
        decision = {
            **identifiers,
            "decision": "APPROVE",
            "idempotency_key": f"pj01-approve-{purpose}",
            "reason": "Revisión sintética independiente de la fuente exacta",
        }
        own_denial = await request(
            "POST",
            "/structured-source-trust/decisions",
            403,
            json={**decision, "idempotency_key": f"pj01-denied-{purpose}"},
        )
        assert own_denial["detail"]["code"] == "SEPARATION_OF_DUTIES_REQUIRED", own_denial
        good = await request(
            "POST", "/structured-source-trust/decisions", json=decision, headers=reviewer_headers
        )
        assert (
            good["trust_state"] == "trusted" and good["independent"] and not good["self_approved"]
        )
        return good

    async def approve_source_revision(doc, revision, purpose, health_use):
        proposal = await propose_source_revision(doc, revision, purpose, health_use)
        return await approve_source_proposal(proposal, purpose)

    async def upload_schedule(name):
        uploaded = await request(
            "POST",
            project + "/documents",
            202,
            files={"file": (name, SCHEDULE_SOURCES[name].encode("utf-8-sig"), "text/csv")},
            data={"document_type": "schedule"},
        )
        assert pending == [], "schedule CSV unexpectedly queued general analysis"
        doc = uploaded["id"]
        [revision] = await request("GET", f"/documents/{doc}/revisions")
        return doc, revision["revision_id"]

    async def approve_reviewed_sources(a):
        await request(
            "POST",
            project + "/documents",
            400,
            files={
                "file": (
                    "cronograma-base.csv",
                    SCHEDULE_SOURCES["cronograma-base.csv"].encode("utf-8-sig"),
                    "text/csv",
                )
            },
            data={"document_type": "contract"},
        )
        rows = (await request("GET", project + "/deadlines"))["items"]
        assert all(row["evidence"]["revision_id"] == str(a.revision_id) for row in rows)
        (fixed,) = [row for row in rows if row["due_date"]]
        (relative,) = [row for row in rows if row["unresolved_reason"] == "relative_to_event"]
        async with independent_sessions(tenant_id) as session:
            read_code = text("SELECT clause_code FROM clauses WHERE id=cast(:id as uuid)")
            fixed_code = await session.scalar(read_code, {"id": fixed["evidence"]["clause_id"]})
            relative_code = await session.scalar(
                read_code, {"id": relative["evidence"]["clause_id"]}
            )
        assert fixed_code.startswith("3") and relative_code.startswith("3")
        baseline = await upload_schedule("cronograma-base.csv")
        forecast = await upload_schedule("cronograma-prevision.csv")
        cases = [
            (
                baseline,
                {
                    "role": "schedule_baseline",
                    "contract_document_id": str(document_id),
                    "milestones": [
                        {
                            "key": "FIN",
                            "clause_code": fixed_code,
                            "quote_contains": "Practical Completion",
                            "completion": True,
                        },
                        {
                            "key": "ESTRUCTURA",
                            "clause_code": relative_code,
                            "quote_contains": "structural milestone",
                            "completion": False,
                        },
                    ],
                },
            ),
            (
                forecast,
                {
                    "role": "schedule_forecast",
                    "baseline_revision_id": baseline[1],
                    "valid_until": CUTOFFS["caducidad_prevision"],
                },
            ),
        ]
        for n, ((doc, rev), use) in enumerate(cases):
            TestClock.move("base_A", tick=-10 + n)
            decision = await approve_source_revision(doc, rev, use["role"], use)
            async with independent_sessions(tenant_id) as session:
                persisted = (
                    await session.execute(
                        text(
                            "SELECT occurred_at, actor, payload FROM project_events WHERE event_id=cast(:id as uuid)"
                        ),
                        {"id": decision["event_id"]},
                    )
                ).one()
                assert persisted.occurred_at == TestClock.now()
                assert persisted.actor == f"user:{reviewer_row.id}"
                assert persisted.payload["source_assessment"] == "HEALTH_USE_APPROVED"
                assert persisted.payload["health_use"]["role"] == use["role"]
                receipts = await read_health_source_receipts(
                    session, tenant_id, project_id, TestClock.now(UTC)
                )
                assert len(receipts) == n + 1, receipts
                assert sum(str(r.evidence.revision_id) == rev for r in receipts) == 1
        return baseline, forecast

    async def check_b10(
        approved, score, band, date, versions, *, forecast_date="2026-01-15", delay_days=15
    ):
        response = await request("GET", project + "/health")
        schedule = response["b10"]["schedule"]
        assert (schedule["score"], schedule["band"]) == (score, band), schedule
        assert schedule["inputs"]["coverage"] == "partial", schedule
        assert schedule["inputs"]["largest_delay_days"] == delay_days, schedule
        assert schedule["inputs"]["approved_baseline"]["revision_id"] == versions[0][1], schedule
        (fixed,) = [m for m in schedule["inputs"]["milestones"] if m["due"] is not None]
        (relative,) = [m for m in schedule["inputs"]["milestones"] if m["due"] is None]
        assert fixed["due"]["date"] == date and fixed["due"]["source"]["revision_id"] == str(
            approved.revision_id
        ), fixed
        assert (
            fixed["forecast"]["date"] == forecast_date
            and fixed["forecast"]["source"]["revision_id"] == versions[1][1]
        ), fixed
        assert relative["exclusion_reason"] == "Plazo sin fecha fija: depende de un hito", relative

    async def scheduled_snapshot(stage, tick):
        # The structured trust endpoint records authority; the real scheduled
        # worker makes the new score visible. Take a fresh snapshot even while
        # the candidate is pending, so stale caching cannot make the test pass.
        TestClock.move(stage, tick=tick)
        with monkeypatch.context() as local:
            local.setattr(snapshot_tasks, "init_db", lambda: None)
            local.setattr(
                snapshot_tasks, "get_raw_session", lambda: independent_sessions(tenant_id)
            )
            result = await snapshot_tasks._write_project_snapshot_async(
                project_id=project_id,
                tenant_id=require_tenant_id(tenant_id),
                trigger="scheduled",
            )
        assert result["status"] == "ok", result
        async with independent_sessions(tenant_id) as session:
            latest = await SqlAlchemyProjectSnapshotRepository(session).latest(
                project_id, tenant_id
            )
        assert latest is not None and str(latest.snapshot_id) == result["snapshot_id"]
        assert latest.captured_at == TestClock.now(), latest

    async def ingest_budget(doc, revision):
        [(queued_doc, queued_revision, generation)] = pending
        pending.clear()
        assert str(queued_doc) == doc and str(queued_revision) == revision
        assert generation is not None
        result = await ingestion_tasks._process(queued_doc, queued_revision, generation=generation)
        assert result["status"] == "success", result

    async def upload_budget(name, amount):
        uploaded = await request(
            "POST",
            project + "/documents",
            202,
            files={"file": (name, workbook("EUR", amount), xlsx_type)},
            data={"document_type": "budget"},
        )
        doc = uploaded["id"]
        [revision] = await request("GET", f"/documents/{doc}/revisions")
        await ingest_budget(doc, revision["revision_id"])
        return doc, revision["revision_id"]

    async def reupload_source(doc, filename, content, mime_type):
        updated = await request(
            "PATCH", f"/documents/{doc}/file", files={"file": (filename, content, mime_type)}
        )
        assert updated["id"] == doc and updated["version"] == 2, updated
        revisions = await request("GET", f"/documents/{doc}/revisions")
        assert {r["rev_no"] for r in revisions} == {1, 2}, revisions
        return next(r["revision_id"] for r in revisions if r["rev_no"] == 2)

    async def check_cost(contracted_id, forecast_id, forecast_amount, score):
        cost = (await request("GET", project + "/health"))["b10"]["cost"]
        assert (cost["score"], cost["reason_code"]) == (score, "cost_scored"), cost
        inputs = cost["inputs"]
        [line] = inputs["lines"]
        assert Decimal(inputs["deviation_amount"]) == Decimal(forecast_amount) - 1000, cost
        assert inputs["currency"] == "EUR"
        for side, revision, amount in (
            ("contracted", contracted_id, "1000"),
            ("forecast", forecast_id, forecast_amount),
        ):
            assert inputs[side + "_source"]["revision_id"] == revision, cost
            assert Decimal(inputs[side]["amount"]) == Decimal(amount), cost
            assert line[side]["source"]["revision_id"] == revision, line
            assert line[side]["source"]["locator"] == "Partidas!D2", line

    xlsx_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

    async def deliver_approval(approved, stage):
        approval_jobs = [
            job for job in snapshot_jobs if job["trigger"] in {"graph_completed", "hitl_correction"}
        ]
        jobs_by_trigger = {j["trigger"]: j for j in approval_jobs}
        assert len(approval_jobs) == len(jobs_by_trigger) == 2, snapshot_jobs
        assert set(jobs_by_trigger) == {"graph_completed", "hitl_correction"}, snapshot_jobs
        async with independent_sessions(tenant_id) as session:
            for trigger, j in jobs_by_trigger.items():
                assert j["tenant_id"] == str(tenant_id) and j["project_id"] == str(project_id), j
                event = (
                    await session.execute(
                        text(
                            "SELECT event_type, resume_operation_id FROM project_events WHERE event_id=cast(:i as uuid) AND project_id=cast(:p as uuid) AND tenant_id=cast(:t as uuid)"
                        ),
                        {"i": j["source_event_id"], "p": project_id, "t": tenant_id},
                    )
                ).one()
                assert (
                    event.event_type == trigger.replace("_", ".")
                    and event.resume_operation_id is not None
                ), event
            assert await latest_approval(session, project_id, tenant_id) == ApprovedRevision(
                approved.revision_id, approved.artifact_id
            )
        with monkeypatch.context() as local:
            local.setattr(snapshot_tasks, "init_db", lambda: None)
            local.setattr(
                snapshot_tasks, "get_raw_session", lambda: independent_sessions(tenant_id)
            )
            for n, j in enumerate(jobs_by_trigger.values()):
                TestClock.move(stage, tick=n)
                payload = {
                    "project_id": UUID(j["project_id"]),
                    "tenant_id": require_tenant_id(j["tenant_id"]),
                    "trigger": j["trigger"],
                    "source_event_id": UUID(j["source_event_id"]),
                }
                written = await snapshot_tasks._write_project_snapshot_async(**payload)
                assert written["status"] == "ok", written
                replayed = await snapshot_tasks._write_project_snapshot_async(**payload)
                assert replayed == written, (replayed, written)
                async with independent_sessions(tenant_id) as session:
                    snap = await SqlAlchemyProjectSnapshotRepository(session).latest(
                        project_id, tenant_id
                    )
                    assert (
                        str(snap.snapshot_id) == written["snapshot_id"]
                        and str(snap.source_event_id) == j["source_event_id"]
                    ), snap
        snapshot_jobs.clear()

    a = await consume(1, "31/12/2025")
    assert not approval_jobs
    assert (await request("GET", project + "/deadlines"))["items"] == []
    await decide(a, "base_A")
    deadline_a = await check_deadlines(a, "2025-12-31", "31/12/2025")
    await verify_a17(a)
    versions = await approve_reviewed_sources(a)
    await deliver_approval(a, "base_A")
    await check_b10(a, 50, "at_risk", "2025-12-31", versions)
    revisions = await request("GET", document + "/revisions")
    assert [(r["rev_no"], r["trust_state"], r["is_current"]) for r in revisions] == [
        (1, "trusted", True)
    ], revisions
    assert not any(
        x["event_type"] == "revision.changed"
        for x in (await request("GET", project + "/timeline"))["items"]
    )
    # Contract A and the two approved schedules remain in force while the
    # budget forecast changes. The contracted XLSX must never be replaced by it.
    TestClock.move("presupuesto_A")
    contracted_doc, contracted_id = await upload_budget("presupuesto-contratado.xlsx", "1000")
    budget_doc, forecast_id = await upload_budget("presupuesto-prevision.xlsx", "1000")
    budget_scope = {"scope_key": "PJ01", "tax_basis": "net"}
    await approve_source_revision(
        contracted_doc,
        contracted_id,
        "presupuesto-contratado",
        {"role": "budget_contracted", "contract_revision_id": str(a.revision_id), **budget_scope},
    )
    budget_use = {
        "role": "budget_forecast",
        "contracted_revision_id": contracted_id,
        "valid_until": CUTOFFS["caducidad_prevision"],
        **budget_scope,
    }
    await approve_source_revision(budget_doc, forecast_id, "presupuesto-prevision-a", budget_use)
    await scheduled_snapshot("presupuesto_A", 1)
    await check_cost(contracted_id, forecast_id, "1000", 100)
    TestClock.move("presupuesto_propuesto")
    budget_b = await reupload_source(
        budget_doc, "presupuesto-prevision.xlsx", workbook("EUR", "1050"), xlsx_type
    )
    await ingest_budget(budget_doc, budget_b)
    proposed_budget = await propose_source_revision(
        budget_doc, budget_b, "presupuesto-prevision-b", budget_use
    )
    await scheduled_snapshot("presupuesto_propuesto", 1)
    await check_cost(contracted_id, forecast_id, "1000", 100)
    TestClock.move("presupuesto_aprobado")
    await approve_source_proposal(proposed_budget, "presupuesto-prevision-b")
    await scheduled_snapshot("presupuesto_aprobado", 1)
    await check_cost(contracted_id, budget_b, "1050", 50)
    await check_b10(a, 50, "at_risk", "2025-12-31", versions)
    assert await check_deadlines(a, "2025-12-31", "31/12/2025") == deadline_a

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
        if x["event_type"] == "revision.changed" and x["document_id"] == str(document_id)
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
    assert all(j["trigger"] not in {"graph_completed", "hitl_correction"} for j in snapshot_jobs), (
        snapshot_jobs
    )
    TestClock.move("C_propuesta")
    await check_b10(a, 50, "at_risk", "2025-12-31", versions)
    await decide(c, "C_aprobada")
    assert await check_deadlines(c, "2026-04-30", "30/04/2026") != deadline_a
    await verify_a17(c)
    await check_b10(a, 50, "at_risk", "2025-12-31", versions)
    await deliver_approval(c, "C_aprobada")
    await check_b10(c, 100, "healthy", "2026-04-30", versions, delay_days=0)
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
    await request("GET", project + "/health", 404, headers=foreign_headers)
    await request("GET", detail_url, 404, headers=foreign_headers)
    await request("GET", project + "/deadlines", 404, headers=foreign_headers)
    TestClock.move("cronograma_propuesto")
    forecast_doc, _ = versions[1]
    forecast_b = await reupload_source(
        forecast_doc,
        "cronograma-prevision.csv",
        SCHEDULE_SOURCES["cronograma-prevision.csv"]
        .replace("2026-01-15", "2026-05-15")
        .encode("utf-8-sig"),
        "text/csv",
    )
    assert pending == [], "schedule CSV unexpectedly queued general analysis"
    proposed_schedule = await propose_source_revision(
        forecast_doc,
        forecast_b,
        "cronograma-prevision-b",
        {
            "role": "schedule_forecast",
            "baseline_revision_id": versions[0][1],
            "valid_until": CUTOFFS["caducidad_prevision"],
        },
    )
    await scheduled_snapshot("cronograma_propuesto", 1)
    await check_b10(c, 100, "healthy", "2026-04-30", versions, delay_days=0)
    TestClock.move("cronograma_aprobado")
    await approve_source_proposal(proposed_schedule, "cronograma-prevision-b")
    await scheduled_snapshot("cronograma_aprobado", 1)
    await check_b10(
        c,
        50,
        "at_risk",
        "2026-04-30",
        (versions[0], (forecast_doc, forecast_b)),
        forecast_date="2026-05-15",
    )
    await check_deadlines(c, "2026-04-30", "30/04/2026")
    TestClock.move("caducidad_prevision", tick=1)
    expired = await request("GET", project + "/health")
    assert expired["b10"]["schedule"]["score"] is None
    assert expired["b10"]["schedule"]["reason_code"] == "forecast_expired"
    async with independent_sessions(tenant_id) as session:
        latest = await SqlAlchemyProjectSnapshotRepository(session).latest(project_id, tenant_id)
        assert latest is not None and latest.health_vector["b10"]["schedule"]["score"] == 50
