"""Real PostgreSQL selection and retry projection on synthetic project rows."""

from datetime import UTC, datetime
from pathlib import Path
from runpy import run_path
from uuid import uuid4

import pytest
from sqlalchemy import text

from src.documents.adapters.persistence.models import DocumentORM
from src.documents.adapters.persistence.processing_failure_reader import (
    read_failure_contexts,
    read_latest_project_failure,
)
from src.documents.application.dtos import FailureCode
from src.documents.domain.models import DocumentStatus, DocumentType
from src.modules.hitl.adapters.persistence.models import ReviewItemORM
from src.modules.hitl.domain.entities import ReviewStatus
from tests.integration.document_flow.test_contract_schedule_completion_flow import _project
from tests.integration.document_flow.test_jv1_ocr_lease_acceptance import _ensure_n4_ledger

pytestmark = pytest.mark.asyncio


async def test_latest_current_failure_is_scoped_and_does_not_include_a_human_review(db, test_user):
    await _ensure_n4_ledger(db)
    provenance_migration = Path(__file__).resolve().parents[3] / (
        "alembic/versions/20261116_0002_n4_window_blocked_provenance.py"
    )
    for statement in run_path(str(provenance_migration))["UPGRADE_STATEMENTS"]:
        await db.execute(text(statement))
    await db.commit()
    tenant = test_user.tenant_id
    project = await _project(db, tenant)
    other_project = await _project(db, tenant)
    other_tenant = uuid4()
    foreign_project = await _project(db, other_tenant)

    def document(
        day,
        *,
        scope=project,
        owner=tenant,
        kind=DocumentType.CONTRACT,
        state=DocumentStatus.ERROR,
        metadata=None,
    ):
        row = DocumentORM(
            id=uuid4(),
            project_id=scope,
            tenant_id=owner,
            document_type=kind,
            filename="sintetico.pdf",
            parsing_error="synthetic private failure",
            upload_status=state,
            document_metadata=metadata or {},
            updated_at=datetime(2026, 12, day, 9, 0),
        )
        db.add(row)
        return row

    eligible = document(
        18,
        state=DocumentStatus.PARSED_PENDING_ANALYSIS,
        metadata={
            "analysis_last_attempt_incomplete": True,
            "analysis_failure_code": "PROCESSING_TIME_LIMIT",
        },
    )
    document(17)
    document(21, scope=other_project)
    document(21, scope=foreign_project, owner=other_tenant)
    document(21, kind=DocumentType.WBS)
    document(21, state=DocumentStatus.ANALYZED, metadata={"analysis_last_attempt_incomplete": True})
    document(
        21,
        state=DocumentStatus.PARSED_PENDING_ANALYSIS,
        metadata={"analysis_last_attempt_incomplete": "true"},
    )
    under_review = document(
        21,
        state=DocumentStatus.PARSED_PENDING_ANALYSIS,
        metadata={"analysis_last_attempt_incomplete": True},
    )
    await db.flush()
    db.add(
        ReviewItemORM(
            item_id=uuid4(),
            item_type="synthetic",
            tenant_id=tenant,
            project_id=project,
            document_id=under_review.id,
            current_status=ReviewStatus.PENDING_REVIEW_REQUIRED,
            sla_due_date=datetime(2026, 12, 22, 9, 0),
        )
    )
    await db.commit()

    assert await read_latest_project_failure(db, tenant, foreign_project) is None
    assert (await read_failure_contexts(db, tenant, project, [under_review.id]))[
        under_review.id
    ].retry_guard is None
    latest = await read_latest_project_failure(db, tenant, project)
    assert latest is not None
    doc_id, failure = latest
    assert doc_id == eligible.id
    assert failure.code == FailureCode.PROCESSING_TIME_LIMIT and failure.retryable
    assert failure.failed_at == datetime(2026, 12, 18, 9, tzinfo=UTC)

    await db.execute(
        text("""
        INSERT INTO document_processing_operations
           (document_id, tenant_id, stage, phase, outcome, updated_at)
        VALUES (:doc, :tenant, 'ANALYSIS', 'PENDING', 'analysis_time_limit', '2026-12-18 08:59:22')
    """),
        {"doc": eligible.id, "tenant": tenant},
    )
    await db.commit()
    latest = await read_latest_project_failure(db, tenant, project)
    assert latest is not None and latest[1].failed_at == datetime(
        2026, 12, 18, 8, 59, 22, tzinfo=UTC
    )

    await db.execute(
        text("""
        UPDATE document_processing_operations
          SET phase = 'RUNNING', lease_expires_at = clock_timestamp() AT TIME ZONE 'UTC' + interval '5 minutes'
        WHERE document_id = :doc AND tenant_id = :tenant
    """),
        {"doc": eligible.id, "tenant": tenant},
    )
    await db.commit()
    assert (await read_failure_contexts(db, tenant, project, [eligible.id]))[
        eligible.id
    ].retry_guard == FailureCode.RETRY_UNAVAILABLE
    assert await read_failure_contexts(db, tenant, other_project, [eligible.id]) == {}
    latest = await read_latest_project_failure(db, tenant, project)
    assert latest is not None and not latest[1].retryable
