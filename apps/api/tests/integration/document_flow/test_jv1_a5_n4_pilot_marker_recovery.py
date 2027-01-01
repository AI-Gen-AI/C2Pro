"""JV1-A5 -- real PostgreSQL acceptance.

A document carrying the ``n4_only_pilot`` marker that is stuck with an expired
lease IS recovered by the reconciler (same fenced ``claim_for_recovery``, same
attempt budget) -- but only where replay cannot duplicate side effects (no N4
billing twice, no ingestion effects replayed). Everything else fails visibly
for manual review instead of staying in PARSING forever.
"""
from __future__ import annotations

from unittest.mock import Mock

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.core import processing_authority as pa
from src.core.processing_authority import ProcessingStage
from src.core.tasks import document_recovery
from src.core.tasks.document_recovery import (
    MAX_RECOVERY_ATTEMPTS,
    N4_MANUAL_REVIEW_MESSAGE,
    _sweep_async,
)
from src.documents.application.n4_only_ingestion_effects_guard import (
    BEFORE_EFFECTS,
    GUARD_KEY,
    MAY_HAVE_OCCURRED,
)
from src.documents.domain.models import DocumentStatus
from tests.integration.document_flow.test_worker_loss_recovery import (  # noqa: F401
    _recovery_migration_surface,
    _seed_document,
    _session_factory,
)

pytestmark = pytest.mark.asyncio


async def _document_row(db: AsyncSession, document_id):
    await db.rollback()
    return (
        await db.execute(
            text(
                "SELECT upload_status::text AS status, parsing_error, document_metadata "
                "FROM documents WHERE id = :d"
            ),
            {"d": document_id},
        )
    ).one()


# ── A5: n4_only_pilot marker no longer blocks recovery ───────────────────────


def _pilot_marker(*, guard_state: str | None = None, state: str = "QUEUED") -> dict:
    marker: dict = {"state": state, "scope": "pilot"}
    if guard_state is not None:
        marker[GUARD_KEY] = {"state": guard_state}
    return marker


def _mocks() -> tuple[Mock, Mock, Mock]:
    ingestion, analysis, pilot = Mock(), Mock(), Mock()
    for task in (ingestion, analysis, pilot):
        task.apply_async = Mock()
    return ingestion, analysis, pilot


async def _sweep(db: AsyncSession, ingestion: Mock, analysis: Mock, pilot: Mock):
    return await _sweep_async(
        stale_after_seconds=60,
        session_factory=_session_factory(db),
        ingestion_task=ingestion,
        analysis_task=analysis,
        pilot_analysis_task=pilot,
    )


async def test_marked_document_stuck_in_parsing_before_effects_is_recovered(
    db: AsyncSession, test_user
) -> None:
    _, document = await _seed_document(
        db,
        tenant_id=test_user.tenant_id,
        user_id=test_user.id,
        status=DocumentStatus.PARSING,
        metadata={"n4_only_pilot": _pilot_marker(guard_state=BEFORE_EFFECTS)},
    )
    ingestion, analysis, pilot = _mocks()

    result = await _sweep(db, ingestion, analysis, pilot)

    assert result["requeued_ingestion"] == 1
    assert result["pilot_recovered"] == 1
    ingestion.apply_async.assert_called_once()
    dispatched = ingestion.apply_async.call_args.kwargs
    assert dispatched["queue"] == "document_ingestion"
    # Same fenced path: the replacement carries the exact claimed authority.
    authority = dispatched["kwargs"]["authority"]
    assert authority["stage"] == "INGESTION"
    assert dispatched["kwargs"]["generation"] == authority["generation"]
    analysis.apply_async.assert_not_called()
    pilot.apply_async.assert_not_called()
    row = await _document_row(db, document.id)
    assert row.document_metadata["processing_recovery"]["attempts"] == 1
    # The marker (and its guard) is untouched.
    assert row.document_metadata["n4_only_pilot"][GUARD_KEY]["state"] == BEFORE_EFFECTS


async def test_marked_document_whose_ingestion_may_have_had_effects_fails_visibly(
    db: AsyncSession, test_user
) -> None:
    _, document = await _seed_document(
        db,
        tenant_id=test_user.tenant_id,
        user_id=test_user.id,
        status=DocumentStatus.PARSING,
        metadata={"n4_only_pilot": _pilot_marker(guard_state=MAY_HAVE_OCCURRED)},
    )
    ingestion, analysis, pilot = _mocks()

    result = await _sweep(db, ingestion, analysis, pilot)

    assert result["failed_retryable"] == 1
    assert result["pilot_manual_review"] == 1
    for task in (ingestion, analysis, pilot):
        task.apply_async.assert_not_called()
    row = await _document_row(db, document.id)
    assert row.status == "error"  # no longer stuck in PARSING
    assert row.parsing_error == N4_MANUAL_REVIEW_MESSAGE
    recovery = row.document_metadata["processing_recovery"]
    assert recovery["reason"] == "n4_only_manual_review_required"


async def test_marked_document_without_ingestion_guard_fails_closed(
    db: AsyncSession, test_user
) -> None:
    _, document = await _seed_document(
        db,
        tenant_id=test_user.tenant_id,
        user_id=test_user.id,
        status=DocumentStatus.PARSING,
        metadata={"n4_only_pilot": _pilot_marker()},
    )
    ingestion, analysis, pilot = _mocks()

    result = await _sweep(db, ingestion, analysis, pilot)

    assert result["pilot_manual_review"] == 1
    ingestion.apply_async.assert_not_called()
    assert (await _document_row(db, document.id)).status == "error"


async def test_marked_recovery_respects_the_same_attempt_budget(
    db: AsyncSession, test_user
) -> None:
    _, document = await _seed_document(
        db,
        tenant_id=test_user.tenant_id,
        user_id=test_user.id,
        status=DocumentStatus.PARSING,
        metadata={
            "n4_only_pilot": _pilot_marker(guard_state=BEFORE_EFFECTS),
            "processing_recovery": {
                "stage": DocumentStatus.PARSING.value,
                "generation": "v1:legacy",
                "attempts": MAX_RECOVERY_ATTEMPTS,
                "outcome": "requeue_ingestion",
            },
        },
    )
    ingestion, analysis, pilot = _mocks()

    result = await _sweep(db, ingestion, analysis, pilot)

    assert result["failed_retryable"] == 1
    assert result["pilot_manual_review"] == 1
    ingestion.apply_async.assert_not_called()
    row = await _document_row(db, document.id)
    assert row.status == "error"
    assert row.parsing_error == N4_MANUAL_REVIEW_MESSAGE


@pytest.fixture
async def n4_ledger(db: AsyncSession):
    """Minimal stand-in for the Alembic-only N4 ledger table (only the columns read)."""
    await db.execute(
        text(
            "CREATE TABLE IF NOT EXISTS public.n4_extraction_runs ("
            "run_id uuid PRIMARY KEY DEFAULT gen_random_uuid(), "
            "tenant_id uuid NOT NULL, document_id uuid NOT NULL)"
        )
    )
    await db.commit()
    yield
    await db.rollback()
    await db.execute(text("DROP TABLE IF EXISTS public.n4_extraction_runs"))
    await db.commit()


async def test_marked_analysis_without_n4_history_goes_to_the_n4_only_task(
    db: AsyncSession, test_user, n4_ledger
) -> None:
    _, document = await _seed_document(
        db,
        tenant_id=test_user.tenant_id,
        user_id=test_user.id,
        status=DocumentStatus.PARSED_PENDING_ANALYSIS,
        metadata={"n4_only_pilot": _pilot_marker(), "parsed_text": "x"},
    )
    ingestion, analysis, pilot = _mocks()

    result = await _sweep(db, ingestion, analysis, pilot)

    assert result["requeued_analysis"] == 1
    assert result["pilot_recovered"] == 1
    # Never the full N4 -> N12 task for a pilot document.
    analysis.apply_async.assert_not_called()
    ingestion.apply_async.assert_not_called()
    pilot.apply_async.assert_called_once()
    dispatched = pilot.apply_async.call_args.kwargs
    assert dispatched["queue"] == "document_analysis"
    assert dispatched["kwargs"]["authority"]["stage"] == "ANALYSIS"
    assert dispatched["kwargs"]["generation"] == dispatched["kwargs"]["authority"]["generation"]
    assert dispatched["kwargs"]["document_id"] == str(document.id)


async def test_marked_analysis_with_prior_n4_run_is_never_replayed(
    db: AsyncSession, test_user, n4_ledger
) -> None:
    """A run row means the provider may have been billed: no automatic duplicate."""
    _, document = await _seed_document(
        db,
        tenant_id=test_user.tenant_id,
        user_id=test_user.id,
        status=DocumentStatus.PARSED_PENDING_ANALYSIS,
        metadata={"n4_only_pilot": _pilot_marker(), "parsed_text": "x"},
    )
    await db.execute(
        text("INSERT INTO public.n4_extraction_runs (tenant_id, document_id) VALUES (:t, :d)"),
        {"t": test_user.tenant_id, "d": document.id},
    )
    await db.commit()
    ingestion, analysis, pilot = _mocks()

    result = await _sweep(db, ingestion, analysis, pilot)

    assert result["pilot_manual_review"] == 1
    for task in (ingestion, analysis, pilot):
        task.apply_async.assert_not_called()
    row = await _document_row(db, document.id)
    assert row.parsing_error == N4_MANUAL_REVIEW_MESSAGE


async def test_marked_analysis_fails_closed_when_the_n4_ledger_is_unavailable(
    db: AsyncSession, test_user
) -> None:
    """Absence of N4 history is unprovable without the ledger: do not replay."""
    _, document = await _seed_document(
        db,
        tenant_id=test_user.tenant_id,
        user_id=test_user.id,
        status=DocumentStatus.PARSED_PENDING_ANALYSIS,
        metadata={"n4_only_pilot": _pilot_marker(), "parsed_text": "x"},
    )
    await db.execute(text("DROP TABLE IF EXISTS public.n4_extraction_runs"))
    await db.commit()
    ingestion, analysis, pilot = _mocks()

    result = await _sweep(db, ingestion, analysis, pilot)

    assert result["pilot_manual_review"] == 1
    pilot.apply_async.assert_not_called()
    assert document_recovery.N4_PILOT_MARKER_KEY in (await _document_row(db, document.id)).document_metadata


async def test_marked_document_with_a_valid_lease_is_not_taken_over(
    db: AsyncSession, test_user
) -> None:
    """The fenced claim still refuses a live owner."""
    _, document = await _seed_document(
        db,
        tenant_id=test_user.tenant_id,
        user_id=test_user.id,
        status=DocumentStatus.PARSING,
        metadata={"n4_only_pilot": _pilot_marker(guard_state=BEFORE_EFFECTS)},
    )
    acquired = await pa.acquire(
        db, tenant_id=test_user.tenant_id, document_id=document.id, stage=ProcessingStage.INGESTION
    )
    assert acquired.authority is not None
    await db.commit()
    ingestion, analysis, pilot = _mocks()

    await _sweep(db, ingestion, analysis, pilot)

    for task in (ingestion, analysis, pilot):
        task.apply_async.assert_not_called()
    assert (await _document_row(db, document.id)).status == "processing"
