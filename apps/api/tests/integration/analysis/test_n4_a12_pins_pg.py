"""A12: real scratch ledger and document metadata; synthetic graph response."""
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.analysis.adapters.graph import n4_governed_bridge as bridge
from src.analysis.application.n4_incremental_runner import N4IncrementalRunner
from src.core.processing_authority import bound_authority
from src.core.tasks import ingestion_tasks
from src.documents.adapters.http.router import read_n4_partial_findings
from src.documents.adapters.persistence.sqlalchemy_document_repository import (
    SqlAlchemyDocumentRepository,
)
from tests.integration.analysis.test_n4_incremental_store_pg import _db_period
from tests.integration.analysis.test_n4_window_runner_pg import (
    _DSN,
    StubProvider,
    _prepare,
    _source,
)

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(not _DSN, reason="requires migrated disposable *_test PostgreSQL (C2PRO_N4_SCRATCH_DSN)"),
]


@pytest.mark.parametrize("case", [
    "pause", "run_mismatch", "digest_mismatch", "ledger_digest_mismatch",
    "ledger_run_mismatch", "failed", "waive", "waive_wrong_sha",
    "waive_pin_mismatch", "waive_unknown", "waive_uncertain_hold", "waive_review_mismatch",
    "waive_fence_mismatch",
])
async def test_a12_reviewable_pins_and_gap_read(monkeypatch, case):
    authority, project, engine = await _prepare()
    source = _source()
    digest = sha256(source.encode()).hexdigest()
    runner = N4IncrementalRunner(
        session_factory=async_sessionmaker(engine, expire_on_commit=False),
        provider=StubProvider(malformed_at=0), enabled=True,
        run_cap_usd="1", per_window_reservation_usd="0.04",
        period_key=_db_period(), max_context_chars=600, overlap_chars=50, max_attempts=1,
    )
    monkeypatch.setattr(bridge, "get_session_factory",
                        lambda: async_sessionmaker(engine, expire_on_commit=False))
    monkeypatch.setattr(ingestion_tasks, "get_document_rag_chunk_count", AsyncMock(return_value=0))
    monkeypatch.setattr(ingestion_tasks, "claim_review_lineage_for_current_attempt", AsyncMock())
    kwargs = {"authority": authority, "project_id": project, "model_safe_text": source,
              "n2_projection_attested": True}
    try:
        await runner.run(**kwargs)
        outcome = await runner.run(**kwargs)
        windows, reservations = await bridge._load_run_ledger(authority.tenant_id, outcome.run_id)
        coverage = bridge.assess_n4_run(outcome=outcome, windows=windows,
                                        reservations=reservations, source_sha256=digest)
        assert coverage["status"] == "COMPLETE_WITH_GAPS"
        assert coverage["gap_windows"] == [0]
        expected = {
            "analysis_n4_run_id": str(outcome.run_id),
            "analysis_n4_revision_id": str(authority.revision_id),
            "analysis_n4_source_sha256": digest,
            "analysis_n4_coverage": coverage,
        }
        graph_result = {
            "analysis_id": None, "human_approval_required": True,
            "n4_incremental_run_id": str(outcome.run_id), "n4_coverage": coverage,
        }
        if case == "run_mismatch":
            graph_result["n4_incremental_run_id"] = str(uuid4())
        elif case == "digest_mismatch":
            graph_result["n4_incremental_source_sha256"] = "f" * 64
        elif case == "ledger_digest_mismatch":
            graph_result["n4_coverage"] = {**coverage, "source_sha256": "f" * 64}
        elif case == "ledger_run_mismatch":
            foreign = str(uuid4())
            graph_result.update(n4_incremental_run_id=foreign,
                                n4_coverage={**coverage, "run_id": foreign})
        elif case == "failed":
            graph_result.update(
                workflow_terminated=True, human_approval_required=False,
                analysis_blocker_code="N4_PARTIAL_RESULTS",
                n4_incremental_run_id=str(uuid4()), n4_incremental_source_sha256="e" * 64,
            )
        async with AsyncSession(engine, expire_on_commit=False) as session:
            await session.execute(text("SELECT set_config('app.current_tenant', :t, true)"),
                                  {"t": str(authority.tenant_id)})
            repo = SqlAlchemyDocumentRepository(session=session)
            await repo.update_metadata(authority.tenant_id, authority.document_id, {
                "parsed_text": source, "parsed_text_revision_id": str(authority.revision_id),
                **(expected if case == "failed" else {}),
            })
            await session.commit()
        async with AsyncSession(engine, expire_on_commit=False) as session:
            await session.execute(text("SELECT set_config('app.current_tenant', :t, true)"),
                                  {"t": str(authority.tenant_id)})
            repo = SqlAlchemyDocumentRepository(session=session)
            document = await repo.get_by_id(authority.tenant_id, authority.document_id)
            assert document is not None
            with bound_authority(authority):
                result, retry, _ = await ingestion_tasks._analyze_owned(
                    session=session, repo=repo, document=document,
                    tenant_id=authority.tenant_id, document_id=authority.document_id,
                    orchestrator=SimpleNamespace(run=AsyncMock(return_value=graph_result)),
                    automatic_retry_available=False, grant=authority,
                )
            assert result["status"] == ("incomplete" if case == "failed" else "waiting_for_review")
            assert retry is False
        async with AsyncSession(engine, expire_on_commit=False) as session:
            await session.execute(text("SELECT set_config('app.current_tenant', :t, true)"),
                                  {"t": str(authority.tenant_id)})
            repo = SqlAlchemyDocumentRepository(session=session)
            saved = await repo.get_by_id(authority.tenant_id, authority.document_id)
            assert saved is not None
            if case in ("pause", "failed") or case.startswith("waive"):
                assert {k: saved.document_metadata[k] for k in expected} == expected
            else:
                assert not any(k in saved.document_metadata for k in expected)
                return
            data = await read_n4_partial_findings(
                project, authority.document_id, uuid4(), authority.tenant_id,
                offset=0, limit=100, repo=repo,
            )
            assert data["run_id"] == str(outcome.run_id)
            assert data["ledger_status"] == "PARTIAL"
            assert data["status"] == "PARTIAL_UNASSESSED"
            assert data["coverage"]["gap_windows"] == [0]
            assert data["coverage"]["examined"] + len(data["coverage"]["gap_windows"]) == outcome.total_windows
            assert data["approvable"] is False
            # The synthetic provider proposes no severity: nothing is invented
            # and the validated severity stays UNASSESSED on the migrated ledger.
            assert all(
                finding["severity"] == "UNASSESSED"
                and finding["severity_proposed"] is None
                and finding["severity_status"] == "UNASSESSED"
                for finding in data["findings"]
            )
        if case.startswith("waive"):
            await _exercise_gap_waiver(engine, authority, project, outcome.run_id, coverage, case)
    finally:
        await engine.dispose()


async def _exercise_gap_waiver(engine, authority, project, run_id, coverage, case):
    from contextlib import asynccontextmanager
    from datetime import UTC, datetime

    from src.analysis.adapters.persistence.n4_approval import N4CoverageGapsError
    from src.analysis.adapters.persistence.n4_incremental_store import retryable_windows
    from src.core.auth.models import UserRole
    from src.modules.hitl.adapters.http.router import get_review_item
    from src.modules.hitl.adapters.persistence.models import ReviewItemORM
    from src.modules.hitl.adapters.persistence.repository import SqlAlchemyReviewQueueRepository
    from src.modules.hitl.adapters.persistence.resume_ownership import acquire
    from src.modules.hitl.domain.entities import ImpactLevel, ReviewStatus

    tenant = authority.tenant_id
    row_id, actor_id = uuid4(), uuid4()
    user = SimpleNamespace(id=actor_id, tenant_id=tenant, role=UserRole.USER, is_active=True)
    async with AsyncSession(engine) as session, session.begin():
        await session.execute(text("SELECT set_config('app.current_tenant', :t, true)"), {"t": str(tenant)})
        # Transitional authorization is isolated to this synthetic tenant.
        await session.execute(text("""
            UPDATE public.tenants SET settings='{"hitl_project_authorization":{"mode":"off"}}'::jsonb
             WHERE id=CAST(:t AS uuid)
        """), {"t": str(tenant)})
        session.add(ReviewItemORM(
            id=row_id, item_id=authority.document_id, item_type="contract", tenant_id=tenant,
            project_id=project, document_id=authority.document_id, current_status=ReviewStatus.PENDING_REVIEW_REQUIRED,
            confidence=0.0, impact_level=ImpactLevel.HIGH, sla_due_date=datetime.now(UTC).replace(tzinfo=None),
            review_type="analysis_critique", thread_id="synthetic-thread", checkpoint_id="synthetic-checkpoint",
            lineage_generation=authority.generation, lineage_fencing_token=authority.fencing_token,
            review_metadata={"analysis_n4_coverage": coverage}, item_data={"n4_coverage": coverage},
        ))
    async with AsyncSession(engine) as session, session.begin():
        await session.execute(text("SELECT set_config('app.current_tenant', :t, true)"), {"t": str(tenant)})
        repo = SqlAlchemyReviewQueueRepository(session, tenant)
        kw = {"user": user, "row_id": row_id, "project_id": project, "document_id": authority.document_id,
              "revision_id": authority.revision_id, "run_id": run_id, "ordinal": 0, "reason": "Synthetic human waiver",
              "source_sha256": "f" * 64 if case == "waive_wrong_sha" else coverage["source_sha256"]}
        if case == "waive_wrong_sha":
            with pytest.raises(ValueError, match="identity mismatch"):
                await repo.record_n4_gap_waiver(**kw)
        else:
            updated = await repo.record_n4_gap_waiver(**kw)
            assert await repo.record_n4_gap_waiver(**kw) == updated
    async with AsyncSession(engine) as session, session.begin():
        await session.execute(text("SELECT set_config('app.current_tenant', :t, true)"), {"t": str(tenant)})
        review = await session.get(ReviewItemORM, row_id)
        doc = await SqlAlchemyDocumentRepository(session).get_by_id(tenant, authority.document_id)
        saved = doc.document_metadata["analysis_n4_coverage"]
        assert saved == review.review_metadata["analysis_n4_coverage"] == review.item_data["n4_coverage"]
        assert saved["examined_windows"] == coverage["examined_windows"]
        assert review.current_status == ReviewStatus.PENDING_REVIEW_REQUIRED
        assert (0 in await retryable_windows(session, tenant_id=tenant, run_id=run_id, max_attempts=3)) == (case == "waive_wrong_sha")
        if case != "waive_wrong_sha":
            assert saved["gaps"][0]["closure_kind"] == "HUMAN_WAIVED_GAP"
            assert saved["gaps"][0]["closed_by"] == str(actor_id)
            assert saved["gaps"][0]["resolution"] == "CLOSED_MANUALLY"
        else:
            assert saved == coverage

    # Corrupt one independent ledger/identity invariant in a synthetic tenant.
    # No provider or production data is used. Even perfectly waived snapshots
    # must not hide an open liability or substitute a different run.
    params = {"t": str(tenant), "d": str(authority.document_id), "r": str(run_id), "row": str(row_id)}
    corruptions = {
        "waive_pin_mismatch": """UPDATE public.documents SET document_metadata=jsonb_set(
            document_metadata, '{analysis_n4_coverage,run_id}', to_jsonb(CAST(:foreign AS text)))
            WHERE id=CAST(:d AS uuid)""",
        "waive_unknown": """UPDATE public.n4_usage_reservations SET status='UNKNOWN', spent_usd=NULL, settled_at=NULL
            WHERE tenant_id=CAST(:t AS uuid) AND run_id=CAST(:r AS uuid) AND window_ordinal=0""",
        "waive_uncertain_hold": """UPDATE public.n4_extraction_windows SET blocked_reason='UNCERTAIN_HOLD'
            WHERE tenant_id=CAST(:t AS uuid) AND run_id=CAST(:r AS uuid) AND ordinal=0""",
        "waive_review_mismatch": """UPDATE public.review_items SET item_data=jsonb_set(
            item_data, '{n4_coverage,source_sha256}', to_jsonb(CAST(:foreign AS text))) WHERE id=CAST(:row AS uuid)""",
        "waive_fence_mismatch": """UPDATE public.n4_extraction_runs SET fencing_token=fencing_token-1
            WHERE tenant_id=CAST(:t AS uuid) AND run_id=CAST(:r AS uuid)""",
    }
    if case in corruptions:
        async with AsyncSession(engine) as session, session.begin():
            await session.execute(text("SELECT set_config('app.current_tenant', :t, true)"), params)
            await session.execute(text(corruptions[case]), params | {"foreign": str(uuid4())})

    expected_approval = case == "waive"
    async with AsyncSession(engine) as session, session.begin():
        await session.execute(text("SELECT set_config('app.current_tenant', :t, true)"), params)
        data = await read_n4_partial_findings(
            project, authority.document_id, uuid4(), tenant, offset=0, limit=100,
            repo=SqlAlchemyDocumentRepository(session),
        )
        assert data["approvable"] is (expected_approval or case == "waive_review_mismatch")
        assert data["trusted"] is False
        assert data["coverage"]["examined"] == coverage["examined_windows"]
        review = await get_review_item(row_id, tenant, SqlAlchemyReviewQueueRepository(session, tenant))
        assert review.approvable is expected_approval

    @asynccontextmanager
    async def claim_session(tenant_id):
        async with AsyncSession(engine) as session, session.begin():
            await session.execute(text("SELECT set_config('app.current_tenant', :t, true)"), {"t": str(tenant_id)})
            yield session

    args = {"review_row_id": row_id, "tenant_id": tenant, "project_id": project,
            "document_id": authority.document_id, "thread_id": "synthetic-thread",
            "source_checkpoint_id": "synthetic-checkpoint", "feedback": "synthetic decision",
            "reviewer": "synthetic reviewer", "session_factory": claim_session}
    if expected_approval:
        ownership, _, refusal = await acquire(**args, decision="approve")
        assert ownership is not None and refusal is None
    else:
        with pytest.raises(N4CoverageGapsError):
            await acquire(**args, decision="approve")
        async with claim_session(tenant) as session:
            assert not await session.scalar(text(
                "SELECT EXISTS(SELECT 1 FROM public.resume_operations WHERE review_row_id=CAST(:row AS uuid))"
            ), params)
        # Rejection must not be blocked by the coverage gate.
        ownership, _, refusal = await acquire(**args, decision="reject")
        assert ownership is not None and refusal is None


@pytest.mark.parametrize("case", ["valid", "wrong_digest", "wrong_run", "foreign_run"])
async def test_a12_first_partial_requires_exact_ledger_and_all_four_pins(monkeypatch, case):
    authority, project, engine = await _prepare()
    source = _source() * 3
    digest = sha256(source.encode()).hexdigest()
    runner = N4IncrementalRunner(
        session_factory=async_sessionmaker(engine, expire_on_commit=False),
        provider=StubProvider(malformed_at=1), enabled=True,
        run_cap_usd="1", per_window_reservation_usd="0.04",
        period_key=_db_period(), max_context_chars=600, overlap_chars=50, max_attempts=1,
    )
    monkeypatch.setattr(ingestion_tasks, "get_document_rag_chunk_count", AsyncMock(return_value=0))
    monkeypatch.setattr(ingestion_tasks, "claim_review_lineage_for_current_attempt", AsyncMock())
    pins = {"analysis_n4_run_id", "analysis_n4_revision_id", "analysis_n4_source_sha256",
            "analysis_n4_coverage"}
    try:
        outcome = await runner.run(
            authority=authority, project_id=project, model_safe_text=source,
            n2_projection_attested=True,
        )
        assert outcome.status == "PARTIAL"
        assert outcome.examined_windows == 1 and outcome.total_windows > 2
        assert outcome.persisted_result_windows == 1
        selected_run = uuid4() if case == "wrong_run" else outcome.run_id
        if case == "foreign_run":
            foreign, foreign_project, foreign_engine = await _prepare()
            try:
                foreign_outcome = await runner.run(
                    authority=foreign, project_id=foreign_project, model_safe_text=source,
                    n2_projection_attested=True,
                )
                selected_run = foreign_outcome.run_id
            finally:
                await foreign_engine.dispose()
        graph_result = {
            "analysis_id": None, "human_approval_required": False, "workflow_terminated": True,
            "analysis_blocker_code": "N4_PARTIAL_RESULTS",
            "n4_incremental_run_id": str(selected_run),
            "n4_incremental_source_sha256": "f" * 64 if case == "wrong_digest" else digest,
        }
        async with AsyncSession(engine, expire_on_commit=False) as session:
            await session.execute(text("SELECT set_config('app.current_tenant', :t, true)"),
                                  {"t": str(authority.tenant_id)})
            repo = SqlAlchemyDocumentRepository(session=session)
            await repo.update_metadata(authority.tenant_id, authority.document_id, {
                "parsed_text": source, "parsed_text_revision_id": str(authority.revision_id),
            })
            await session.commit()
        async with AsyncSession(engine, expire_on_commit=False) as session:
            await session.execute(text("SELECT set_config('app.current_tenant', :t, true)"),
                                  {"t": str(authority.tenant_id)})
            repo = SqlAlchemyDocumentRepository(session=session)
            document = await repo.get_by_id(authority.tenant_id, authority.document_id)
            assert document is not None
            with bound_authority(authority):
                result, retry, _ = await ingestion_tasks._analyze_owned(
                    session=session, repo=repo, document=document,
                    tenant_id=authority.tenant_id, document_id=authority.document_id,
                    orchestrator=SimpleNamespace(run=AsyncMock(return_value=graph_result)),
                    automatic_retry_available=False, grant=authority,
                )
            assert result["status"] == "incomplete" and not retry
        async with AsyncSession(engine, expire_on_commit=False) as session:
            await session.execute(text("SELECT set_config('app.current_tenant', :t, true)"),
                                  {"t": str(authority.tenant_id)})
            repo = SqlAlchemyDocumentRepository(session=session)
            saved = await repo.get_by_id(authority.tenant_id, authority.document_id)
            assert saved is not None
            metadata = saved.document_metadata
            if case != "valid":
                assert not pins.intersection(metadata)
                return
            assert pins.issubset(metadata)
            assert metadata["analysis_n4_run_id"] == str(outcome.run_id)
            assert metadata["analysis_n4_revision_id"] == str(authority.revision_id)
            assert metadata["analysis_n4_source_sha256"] == digest
            coverage = metadata["analysis_n4_coverage"]
            assert coverage["status"] == "INCOMPLETE"
            assert coverage["run_id"] == str(outcome.run_id) and coverage["source_sha256"] == digest
            assert coverage["examined_windows"] == 1 and coverage["total_windows"] == outcome.total_windows
            assert coverage["gap_windows"] == [1] and coverage["gaps"][0]["ordinal"] == 1
            data = await read_n4_partial_findings(
                project, authority.document_id, uuid4(), authority.tenant_id,
                offset=0, limit=100, repo=repo,
            )
            assert data["status"] == "PARTIAL_UNASSESSED" and not data["approvable"]
            assert data["coverage"]["gap_windows"] == [1]
            assert data["run_id"] == str(outcome.run_id)
    finally:
        await engine.dispose()


@pytest.mark.parametrize("case", ["legacy_document", "legacy_no_document", "orphan_pin"])
async def test_a16c_legacy_approval_without_n4_run(case):
    from datetime import UTC, datetime

    from src.analysis.adapters.persistence.n4_approval import (
        N4CoverageGapsError,
        review_n4_approvable,
    )
    from src.modules.hitl.adapters.persistence.models import ReviewItemORM
    from src.modules.hitl.adapters.persistence.repository import SqlAlchemyReviewQueueRepository
    from src.modules.hitl.domain.entities import ImpactLevel, ReviewStatus

    authority, project, engine = await _prepare()
    tenant = authority.tenant_id
    document = None if case == "legacy_no_document" else authority.document_id
    row_id = uuid4()
    params = {"t": str(tenant), "d": str(authority.document_id), "row": str(row_id)}
    try:
        async with AsyncSession(engine) as session, session.begin():
            await session.execute(text("SELECT set_config('app.current_tenant', :t, true)"), params)
            assert not await session.scalar(text("""
                SELECT EXISTS(SELECT 1 FROM public.n4_extraction_runs
                    WHERE tenant_id=CAST(:t AS uuid) AND document_id=CAST(:d AS uuid))
            """), params)
            if case == "orphan_pin":
                # A missing ledger is not a legacy exemption once N4 is pinned.
                await session.execute(text("""
                    UPDATE public.documents SET document_metadata=
                        COALESCE(document_metadata, '{}'::jsonb) || jsonb_build_object('analysis_n4_run_id', CAST(:run AS text))
                    WHERE id=CAST(:d AS uuid)
                """), params | {"run": str(uuid4())})
            session.add(ReviewItemORM(
                id=row_id, item_id=document or uuid4(), item_type="contract", tenant_id=tenant,
                project_id=project, document_id=document, current_status=ReviewStatus.PENDING_REVIEW_REQUIRED,
                confidence=0.9, impact_level=ImpactLevel.HIGH,
                sla_due_date=datetime.now(UTC).replace(tzinfo=None),
                review_metadata={}, item_data={},
            ))
        async with AsyncSession(engine) as session, session.begin():
            await session.execute(text("SELECT set_config('app.current_tenant', :t, true)"), params)
            result = await review_n4_approvable(
                session, tenant_id=tenant, review_row_id=row_id, document_id=document,
            )
            assert result is (False if case == "orphan_pin" else None)
        async with AsyncSession(engine) as session, session.begin():
            await session.execute(text("SELECT set_config('app.current_tenant', :t, true)"), params)
            repo = SqlAlchemyReviewQueueRepository(session, tenant)
            item = await repo.get_review_item_by_row_id(row_id)
            assert item is not None
            item.current_status = ReviewStatus.APPROVED
            if case == "orphan_pin":
                with pytest.raises(N4CoverageGapsError):
                    await repo.update_review_item(item)
            else:
                await repo.update_review_item(item)
        async with AsyncSession(engine) as session, session.begin():
            await session.execute(text("SELECT set_config('app.current_tenant', :t, true)"), params)
            review = await session.get(ReviewItemORM, row_id)
            assert review.current_status == (
                ReviewStatus.PENDING_REVIEW_REQUIRED if case == "orphan_pin" else ReviewStatus.APPROVED
            )
    finally:
        await engine.dispose()
