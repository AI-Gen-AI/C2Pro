"""#711 recovery classification contracts.

These tests define the bounded recovery decision independently from database
scanning so tenant/RLS plumbing cannot blur the product semantics.
"""
from __future__ import annotations

from src.core.tasks.document_recovery import (
    _CLAIM_SQL,
    _SCAN_SQL,
    MAX_RECOVERY_ATTEMPTS,
    RecoveryAction,
    classify_stale_document,
    recovery_attempts_for,
)
from src.documents.domain.models import DocumentStatus
from src.documents.ports.rag_ingestion_service import RagIngestionOutcome


def test_stale_parsing_requeues_ingestion() -> None:
    assert (
        classify_stale_document(
            status=DocumentStatus.PARSING,
            hitl_pending=False,
            attempts=0,
            rag_outcome=None,
        )
        is RecoveryAction.REQUEUE_INGESTION
    )


def test_stale_analysis_pending_requeues_analysis() -> None:
    assert (
        classify_stale_document(
            status=DocumentStatus.PARSED_PENDING_ANALYSIS,
            hitl_pending=False,
            attempts=0,
            rag_outcome=RagIngestionOutcome.INGESTED.value,
        )
        is RecoveryAction.REQUEUE_ANALYSIS
    )


def test_hitl_pending_is_never_recovered_as_abandoned_work() -> None:
    assert (
        classify_stale_document(
            status=DocumentStatus.PARSED_PENDING_ANALYSIS,
            hitl_pending=True,
            attempts=0,
            rag_outcome=RagIngestionOutcome.INGESTED.value,
        )
        is RecoveryAction.SKIP
    )


def test_exhausted_recovery_budget_becomes_retryable_failure() -> None:
    assert (
        classify_stale_document(
            status=DocumentStatus.PARSING,
            hitl_pending=False,
            attempts=MAX_RECOVERY_ATTEMPTS,
            rag_outcome=None,
        )
        is RecoveryAction.FAIL_RETRYABLE
    )


def test_provider_misconfiguration_does_not_burn_transient_retries() -> None:
    assert (
        classify_stale_document(
            status=DocumentStatus.PARSED_PENDING_ANALYSIS,
            hitl_pending=False,
            attempts=0,
            rag_outcome=RagIngestionOutcome.MISCONFIGURED.value,
        )
        is RecoveryAction.FAIL_RETRYABLE
    )


def test_recovery_attempt_budget_is_scoped_to_stage_and_document_generation() -> None:
    metadata = {
        "processing_recovery": {
            "stage": DocumentStatus.PARSING.value,
            "generation": "v2:revision-b",
            "attempts": 2,
        }
    }

    assert (
        recovery_attempts_for(
            metadata,
            stage=DocumentStatus.PARSING,
            generation="v2:revision-b",
        )
        == 2
    )
    assert (
        recovery_attempts_for(
            metadata,
            stage=DocumentStatus.PARSED_PENDING_ANALYSIS,
            generation="v2:revision-b",
        )
        == 0
    )
    assert (
        recovery_attempts_for(
            metadata,
            stage=DocumentStatus.PARSING,
            generation="v3:revision-c",
        )
        == 0
    )



def test_cross_tenant_discovery_uses_minimal_internal_projection() -> None:
    sql = str(_SCAN_SQL)
    assert "system_recovery.document_work_index" in sql
    assert "FROM documents" not in sql
    assert "FROM public.documents" not in sql
    assert "upload_status" in sql
    assert "updated_at" in sql



def test_recovery_claim_revalidates_and_locks_heartbeat_lease() -> None:
    sql = str(_CLAIM_SQL)
    assert "system_recovery.document_work_index recovery" in sql
    assert "COALESCE(recovery.heartbeat_at, recovery.updated_at)" in sql
    assert "recovery.upload_status = d.upload_status::text" in sql
    assert "FOR UPDATE OF d, recovery SKIP LOCKED" in sql


# --- JV1-A5: n4_only_pilot marker no longer blocks recovery outright -------------------

import pytest  # noqa: E402

from src.core.tasks.document_recovery import n4_marked_work_is_safe_to_replay  # noqa: E402
from src.documents.application.n4_only_ingestion_effects_guard import (  # noqa: E402
    BEFORE_EFFECTS,
    GUARD_KEY,
    MAY_HAVE_OCCURRED,
)


def _marker(state: str = "QUEUED", guard_state: str | None = None) -> dict:
    marker: dict = {"state": state}
    if guard_state is not None:
        marker[GUARD_KEY] = {"state": guard_state}
    return marker


@pytest.mark.parametrize(
    ("status", "marker", "has_history", "safe"),
    [
        # Ingestion: only a previous attempt that died BEFORE any external effect.
        (DocumentStatus.PARSING, _marker(guard_state=BEFORE_EFFECTS), False, True),
        (DocumentStatus.PARSING, _marker(guard_state=MAY_HAVE_OCCURRED), False, False),
        (DocumentStatus.PARSING, _marker(), False, False),  # no guard: fail closed
        (DocumentStatus.PARSING, _marker("PROPOSED_N12_UNASSESSED", BEFORE_EFFECTS), False, False),
        # Analysis: only while no N4 run/receipt exists for the document.
        (DocumentStatus.PARSED_PENDING_ANALYSIS, _marker(), False, True),
        (DocumentStatus.PARSED_PENDING_ANALYSIS, _marker(), True, False),
        (DocumentStatus.PARSED_PENDING_ANALYSIS, _marker("NO_FINDINGS_UNASSESSED"), False, False),
        (DocumentStatus.ANALYZED, _marker(), False, False),
    ],
)
def test_marked_pilot_replay_is_allowed_only_without_possible_side_effects(
    status: DocumentStatus, marker: dict, has_history: bool, safe: bool
) -> None:
    assert (
        n4_marked_work_is_safe_to_replay(
            status=status, marker=marker, has_n4_history=has_history
        )
        is safe
    )
