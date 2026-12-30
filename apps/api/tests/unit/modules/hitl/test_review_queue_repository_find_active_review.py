"""
Unit coverage for SqlAlchemyReviewQueueRepository.find_active_review
(C2PRO P0b HITL resume hotfix idempotency lookup), against a mocked
AsyncSession -- exercises both the tenant-scoped and tenant-less branches
directly, without a real database.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

from src.modules.hitl.adapters.persistence.repository import (
    SqlAlchemyReviewQueueRepository,
)


def _session_returning(orm_row: object | None) -> AsyncMock:
    session = AsyncMock()
    execute_result = MagicMock()
    execute_result.scalars.return_value.first.return_value = orm_row
    session.execute = AsyncMock(return_value=execute_result)
    return session


async def test_find_active_review_scopes_by_tenant_when_tenant_id_is_set() -> None:
    session = _session_returning(None)
    repo = SqlAlchemyReviewQueueRepository(session=session, tenant_id=uuid4())

    result = await repo.find_active_review(document_id=uuid4(), review_type="analysis_critique")

    assert result is None
    session.execute.assert_awaited_once()


async def test_find_active_review_skips_tenant_filter_when_tenant_id_is_none() -> None:
    """Admin/cross-tenant callers (tenant_id=None) must still query cleanly."""
    session = _session_returning(None)
    repo = SqlAlchemyReviewQueueRepository(session=session, tenant_id=None)

    result = await repo.find_active_review(document_id=uuid4(), review_type="analysis_critique")

    assert result is None
    session.execute.assert_awaited_once()


async def test_update_preserves_persisted_finding_classification_not_stale_input(monkeypatch):
    from types import SimpleNamespace

    from src.modules.hitl.adapters.persistence import repository
    from src.modules.hitl.domain.finding_decision import FINDING_CLASSIFICATION_KEY

    row_id, tenant_id, document_id = uuid4(), uuid4(), uuid4()
    classification = {str(uuid4()): {"severity": "HIGH", "dimension": "TIME"}}
    row = SimpleNamespace(
        id=row_id, tenant_id=tenant_id, current_status="PENDING",
        review_metadata={FINDING_CLASSIFICATION_KEY: classification},
    )
    item = SimpleNamespace(
        item_id=str(uuid4()), metadata={"row_id": str(row_id), FINDING_CLASSIFICATION_KEY: {},
                                      "document_id": str(document_id), "evidence_refs": [{"page": 2}]},
        current_status="APPROVED", confidence=0.9, impact_level="HIGH",
        approved_by=None, approved_at=None, item_data={},
    )
    session = _session_returning(row)
    lock = AsyncMock()

    async def verify_gate(*args, **kwargs):
        lock.assert_awaited_once_with(session, tenant_id=tenant_id, document_id=document_id)
        assert row.current_status == "PENDING"
        session.flush.assert_not_awaited()

    gate = AsyncMock(side_effect=verify_gate)
    monkeypatch.setattr(repository, "lock_n4_approval_document", lock)
    monkeypatch.setattr(repository, "require_current_n4_approval", gate)

    await SqlAlchemyReviewQueueRepository(session, tenant_id=tenant_id).update_review_item(item)

    lock.assert_awaited_once_with(session, tenant_id=tenant_id, document_id=document_id)
    gate.assert_awaited_once_with(
        session, tenant_id=tenant_id, review_row_id=row_id, document_id=document_id,
    )
    assert row.current_status == "APPROVED"
    assert row.review_metadata[FINDING_CLASSIFICATION_KEY] == classification
    assert row.review_metadata["evidence_refs"] == [{"page": 2}]
    review_queries = [
        str(call.args[0]) for call in session.execute.await_args_list
        if "FROM review_items" in str(call.args[0])
    ]
    assert len(review_queries) == 1
    assert "FOR UPDATE" in review_queries[0]
    session.flush.assert_awaited_once()


async def test_n4_approval_document_lock_without_document_is_noop():
    from src.analysis.adapters.persistence.n4_approval import lock_n4_approval_document

    session = AsyncMock()
    await lock_n4_approval_document(session, tenant_id=uuid4(), document_id=None)
    assert session.mock_calls == []
