"""#711 deterministic worker-loss recovery acceptance.

A native process death is nondeterministic to time in CI. These tests seed the
exact durable states a death can leave behind, then exercise the production
reconciler against PostgreSQL. Celery dispatch itself is replaced only at the
broker boundary so assertions can prove what would be enqueued.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.tasks.document_recovery import (
    MAX_RECOVERY_ATTEMPTS,
    _sweep_async,
)
from src.documents.adapters.persistence.models import DocumentORM
from src.documents.domain.models import DocumentStatus, DocumentType
from src.modules.hitl.adapters.persistence.models import ReviewItemORM
from src.modules.hitl.domain.entities import ImpactLevel, ReviewStatus
from src.projects.adapters.persistence.models import ProjectORM


# The normal integration bootstrap recreates the public schema from ORM
# metadata after Alembic. That is intentional, but PostgreSQL triggers are not
# represented in ORM metadata, so the #711 documents trigger is removed while
# its migration-owned function/projection in system_recovery remains. Restore
# only that trigger here; Migrations Check independently proves the migration
# creates the function/table/privileges from scratch.
@pytest_asyncio.fixture(autouse=True)
async def _recovery_migration_surface(db: AsyncSession, test_user):
    tenant_id = test_user.tenant_id
    artifacts = (
        await db.execute(
            text(
                """
                SELECT
                    to_regclass('system_recovery.document_work_index') AS work_index,
                    to_regprocedure(
                        'system_recovery.sync_document_work_index()'
                    ) AS sync_function
                """
            )
        )
    ).one()
    assert artifacts.work_index is not None
    assert artifacts.sync_function is not None

    await db.execute(
        text("DROP TRIGGER IF EXISTS trg_documents_recovery_index ON public.documents")
    )
    await db.execute(
        text(
            """
            CREATE TRIGGER trg_documents_recovery_index
            AFTER INSERT OR UPDATE ON public.documents
            FOR EACH ROW
            EXECUTE FUNCTION system_recovery.sync_document_work_index()
            """
        )
    )
    await db.commit()

    yield

    await db.rollback()
    await db.execute(
        text("SELECT set_config('app.current_tenant', :tenant, true)"),
        {"tenant": str(tenant_id)},
    )
    await db.execute(
        text("DELETE FROM review_items WHERE tenant_id = CAST(:tenant AS uuid)"),
        {"tenant": str(tenant_id)},
    )
    await db.execute(
        text("DELETE FROM documents WHERE tenant_id = CAST(:tenant AS uuid)"),
        {"tenant": str(tenant_id)},
    )
    await db.execute(
        text("DELETE FROM projects WHERE tenant_id = CAST(:tenant AS uuid)"),
        {"tenant": str(tenant_id)},
    )
    await db.commit()


def _stale_time() -> datetime:
    return (datetime.now(UTC) - timedelta(minutes=30)).replace(tzinfo=None)


def _session_factory(db: AsyncSession):
    @asynccontextmanager
    async def _factory(tenant_id):
        if tenant_id is not None:
            await db.execute(
                text("SELECT set_config('app.current_tenant', :tenant, true)"),
                {"tenant": str(tenant_id)},
            )
        yield db
        await db.commit()

    return _factory


async def _seed_document(
    db: AsyncSession,
    *,
    tenant_id,
    user_id,
    status: DocumentStatus,
    metadata: dict | None = None,
) -> tuple[ProjectORM, DocumentORM]:
    project = ProjectORM(
        id=uuid4(),
        tenant_id=tenant_id,
        name=f"Recovery {uuid4().hex[:8]}",
        project_type="construction",
        status="active",
    )
    document = DocumentORM(
        id=uuid4(),
        tenant_id=tenant_id,
        project_id=project.id,
        document_type=DocumentType.CONTRACT,
        filename="recovery-contract.pdf",
        upload_status=status,
        document_metadata=metadata or {},
        created_by=user_id,
        updated_at=_stale_time(),
    )
    # ProjectORM/DocumentORM do not expose an ORM relationship that lets
    # SQLAlchemy infer flush ordering here. Persist the FK parent explicitly
    # before the document so this acceptance test exercises recovery semantics,
    # not unit-of-work ordering.
    db.add(project)
    await db.flush()
    db.add(document)
    await db.commit()

    projected = (
        await db.execute(
            text(
                """
                SELECT tenant_id, upload_status, updated_at
                  FROM system_recovery.document_work_index
                 WHERE document_id = :document_id
                """
            ),
            {"document_id": document.id},
        )
    ).one()
    assert projected.tenant_id == tenant_id
    assert projected.upload_status == status.value
    assert projected.updated_at <= datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=20)

    return project, document


@pytest.mark.asyncio
async def test_stale_parsing_is_requeued_once_and_terminal_state_stops_recovery(
    db: AsyncSession,
    test_user,
) -> None:
    _, document = await _seed_document(
        db,
        tenant_id=test_user.tenant_id,
        user_id=test_user.id,
        status=DocumentStatus.PARSING,
    )
    ingestion = Mock()
    ingestion.apply_async = Mock()
    analysis = Mock()
    analysis.apply_async = Mock()

    first = await _sweep_async(
        stale_after_seconds=60,
        session_factory=_session_factory(db),
        ingestion_task=ingestion,
        analysis_task=analysis,
    )

    assert first["requeued_ingestion"] == 1
    ingestion.apply_async.assert_called_once()
    dispatched = ingestion.apply_async.call_args.kwargs
    assert dispatched["queue"] == "document_ingestion"
    assert dispatched["kwargs"]["document_id"] == str(document.id)
    assert dispatched["kwargs"]["revision_id"] is None
    # #711: the replacement task carries the exact authority the sweep claimed.
    authority = dispatched["kwargs"]["authority"]
    assert authority["stage"] == "INGESTION"
    assert authority["fencing_token"] == 1
    await db.refresh(document)
    recovery = document.document_metadata["processing_recovery"]
    assert recovery["attempts"] == 1
    assert recovery["stage"] == DocumentStatus.PARSING.value

    document.upload_status = DocumentStatus.ANALYZED
    document.updated_at = _stale_time()
    await db.commit()

    second = await _sweep_async(
        stale_after_seconds=60,
        session_factory=_session_factory(db),
        ingestion_task=ingestion,
        analysis_task=analysis,
    )

    assert second["scanned"] == 0
    assert ingestion.apply_async.call_count == 1
    analysis.apply_async.assert_not_called()


@pytest.mark.asyncio
async def test_recovery_claim_renews_lease_before_replacement_worker_heartbeat(
    db: AsyncSession,
    test_user,
) -> None:
    """A second beat tick must not redispatch the same just-claimed candidate."""
    _, document = await _seed_document(
        db,
        tenant_id=test_user.tenant_id,
        user_id=test_user.id,
        status=DocumentStatus.PARSING,
    )
    ingestion = Mock()
    ingestion.apply_async = Mock()
    analysis = Mock()
    analysis.apply_async = Mock()

    first = await _sweep_async(
        stale_after_seconds=60,
        session_factory=_session_factory(db),
        ingestion_task=ingestion,
        analysis_task=analysis,
    )
    assert first["requeued_ingestion"] == 1

    lease = (
        await db.execute(
            text(
                """
                SELECT heartbeat_at
                  FROM system_recovery.document_work_index
                 WHERE document_id = :document_id
                """
            ),
            {"document_id": document.id},
        )
    ).one()
    assert lease.heartbeat_at is not None
    assert lease.heartbeat_at > datetime.now(UTC).replace(tzinfo=None) - timedelta(
        seconds=30
    )

    # Simulate the next beat tick arriving before the replacement worker has
    # emitted its own heartbeat. The scheduler-owned lease must suppress it.
    second = await _sweep_async(
        stale_after_seconds=60,
        session_factory=_session_factory(db),
        ingestion_task=ingestion,
        analysis_task=analysis,
    )

    assert second["scanned"] == 0
    assert ingestion.apply_async.call_count == 1
    analysis.apply_async.assert_not_called()


@pytest.mark.asyncio
async def test_recent_worker_heartbeat_prevents_false_stale_recovery(
    db: AsyncSession,
    test_user,
) -> None:
    _, document = await _seed_document(
        db,
        tenant_id=test_user.tenant_id,
        user_id=test_user.id,
        status=DocumentStatus.PARSING,
    )
    await db.execute(
        text(
            """
            UPDATE system_recovery.document_work_index
               SET heartbeat_at = clock_timestamp() AT TIME ZONE 'UTC'
             WHERE document_id = :document_id
            """
        ),
        {"document_id": document.id},
    )
    await db.commit()

    ingestion = Mock()
    ingestion.apply_async = Mock()
    analysis = Mock()
    analysis.apply_async = Mock()

    active = await _sweep_async(
        stale_after_seconds=60,
        session_factory=_session_factory(db),
        ingestion_task=ingestion,
        analysis_task=analysis,
    )

    assert active["scanned"] == 0
    ingestion.apply_async.assert_not_called()
    analysis.apply_async.assert_not_called()

    await db.execute(
        text(
            """
            UPDATE system_recovery.document_work_index
               SET heartbeat_at = :stale
             WHERE document_id = :document_id
            """
        ),
        {"document_id": document.id, "stale": _stale_time()},
    )
    await db.commit()

    abandoned = await _sweep_async(
        stale_after_seconds=60,
        session_factory=_session_factory(db),
        ingestion_task=ingestion,
        analysis_task=analysis,
    )

    assert abandoned["requeued_ingestion"] == 1
    ingestion.apply_async.assert_called_once()


@pytest.mark.asyncio
async def test_stale_analysis_pending_requeues_analysis_not_parsing(
    db: AsyncSession,
    test_user,
) -> None:
    _, document = await _seed_document(
        db,
        tenant_id=test_user.tenant_id,
        user_id=test_user.id,
        status=DocumentStatus.PARSED_PENDING_ANALYSIS,
        metadata={"rag_ingestion_outcome": "ingested"},
    )
    ingestion = Mock()
    ingestion.apply_async = Mock()
    analysis = Mock()
    analysis.apply_async = Mock()

    result = await _sweep_async(
        stale_after_seconds=60,
        session_factory=_session_factory(db),
        ingestion_task=ingestion,
        analysis_task=analysis,
    )

    assert result["requeued_analysis"] == 1
    ingestion.apply_async.assert_not_called()
    analysis.apply_async.assert_called_once()
    dispatched = analysis.apply_async.call_args.kwargs
    assert dispatched["queue"] == "document_analysis"
    assert dispatched["kwargs"]["tenant_id"] == str(test_user.tenant_id)
    assert dispatched["kwargs"]["document_id"] == str(document.id)
    # #711: the replacement task carries the exact authority the sweep claimed.
    assert dispatched["kwargs"]["authority"]["stage"] == "ANALYSIS"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "review_status",
    [
        ReviewStatus.PENDING_REVIEW_REQUIRED,
        ReviewStatus.PENDING_REVIEW_CONDITIONAL,
        ReviewStatus.ESCALATED,
    ],
)
async def test_pending_hitl_is_excluded_from_stale_analysis_recovery(
    db: AsyncSession,
    test_user,
    review_status: ReviewStatus,
) -> None:
    project, document = await _seed_document(
        db,
        tenant_id=test_user.tenant_id,
        user_id=test_user.id,
        status=DocumentStatus.PARSED_PENDING_ANALYSIS,
        metadata={"rag_ingestion_outcome": "ingested"},
    )
    review = ReviewItemORM(
        id=uuid4(),
        item_id=uuid4(),
        item_type="analysis_finding",
        current_status=review_status,
        confidence=0.5,
        impact_level=ImpactLevel.HIGH,
        tenant_id=test_user.tenant_id,
        sla_due_date=datetime.now(UTC).replace(tzinfo=None) + timedelta(days=1),
        item_data={},
        review_metadata={},
        project_id=project.id,
        document_id=document.id,
        review_type="analysis",
    )
    db.add(review)
    await db.commit()

    ingestion = Mock()
    ingestion.apply_async = Mock()
    analysis = Mock()
    analysis.apply_async = Mock()

    result = await _sweep_async(
        stale_after_seconds=60,
        session_factory=_session_factory(db),
        ingestion_task=ingestion,
        analysis_task=analysis,
    )

    assert result["skipped_hitl"] == 1
    ingestion.apply_async.assert_not_called()
    analysis.apply_async.assert_not_called()


@pytest.mark.asyncio
async def test_exhausted_recovery_becomes_error_and_preserves_retry_path(
    db: AsyncSession,
    test_user,
) -> None:
    metadata = {
        "processing_recovery": {
            "stage": DocumentStatus.PARSING.value,
            "generation": "v1:legacy",
            "attempts": MAX_RECOVERY_ATTEMPTS,
            "outcome": "requeue_ingestion",
        }
    }
    _, document = await _seed_document(
        db,
        tenant_id=test_user.tenant_id,
        user_id=test_user.id,
        status=DocumentStatus.PARSING,
        metadata=metadata,
    )
    ingestion = Mock()
    ingestion.apply_async = Mock()
    analysis = Mock()
    analysis.apply_async = Mock()

    result = await _sweep_async(
        stale_after_seconds=60,
        session_factory=_session_factory(db),
        ingestion_task=ingestion,
        analysis_task=analysis,
    )

    assert result["failed_retryable"] == 1
    ingestion.apply_async.assert_not_called()
    analysis.apply_async.assert_not_called()

    # Recovery uses SQL UPDATE directly; refresh the ORM identity-map entry
    # before asserting the durable state.
    await db.refresh(document)
    assert document.upload_status is DocumentStatus.ERROR
    row = document
    assert "retry is available" in (row.parsing_error or "").lower()
    assert (
        row.document_metadata["processing_recovery"]["outcome"]
        == "fail_retryable"
    )
