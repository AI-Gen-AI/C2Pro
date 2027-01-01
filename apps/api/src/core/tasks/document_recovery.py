"""Bounded recovery for documents abandoned by async worker loss.

Issue #711 / #706: a worker crash must not leave a document in processing forever.
The primary ingestion guarantee is Celery late-ACK redelivery. This periodic
reconciler is the durable backstop for broker/enqueue loss and for analysis
tasks, which intentionally do not use late ACK until mid-graph replay is proven
safe.

The sweep is deliberately conservative:
- only stale PARSING / PARSED_PENDING_ANALYSIS documents are candidates;
- the discovery index is only a hint: a document is recovered only when its
  processing authority has no valid owner by PostgreSQL's clock (#711), and
  the takeover mints a new attempt + fencing token that is handed to exactly
  one replacement task;
- pending HITL review is never treated as abandoned work;
- every candidate is rechecked under its own tenant and a row lock;
- attempts are bounded per document generation and processing stage;
- provider misconfiguration fails to an explicit retryable ERROR instead of
  burning transient retries forever;
- an ``n4_only_pilot``-marked document is recovered through the SAME fenced
  claim and attempt budget, but only where replay cannot duplicate side effects
  (see ``n4_marked_work_is_safe_to_replay``); anything else is failed visibly
  for manual review instead of staying in PARSING forever.
"""
from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from enum import StrEnum
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import text

from src.core import processing_authority
from src.core.processing_authority import ProcessingStage
from src.core.tasks.async_runtime import run_async_db_task
from src.core.tasks.celery_app import celery_app
from src.core.tasks.queues import QUEUE_ANALYSIS, QUEUE_INGESTION
from src.documents.application.n4_only_ingestion_effects_guard import (
    BEFORE_EFFECTS,
    GUARD_KEY,
)
from src.documents.domain.models import DocumentStatus
from src.documents.domain.upload_policy import is_analysis_excluded
from src.documents.ports.rag_ingestion_service import RagIngestionOutcome

logger = structlog.get_logger()

DEFAULT_BATCH_SIZE = 20
DEFAULT_STALE_AFTER_SECONDS = 900
MAX_RECOVERY_ATTEMPTS = 3
RECOVERY_METADATA_KEY = "processing_recovery"
ORIGINAL_ERROR_MAX_CHARS = 500
N4_PILOT_MARKER_KEY = "n4_only_pilot"
#: Marker ``state`` of a pilot that has not produced its N4 result yet.
N4_PILOT_QUEUED_STATE = "QUEUED"
N4_MANUAL_REVIEW_MESSAGE = (
    "El procesamiento se interrumpió y no puede reanudarse automáticamente; "
    "requiere revisión manual."
)

_SCAN_SQL = text(
    """
    SELECT document_id AS id, tenant_id
      FROM system_recovery.document_work_index
     WHERE upload_status IN (:status_parsing, :status_analysis_pending)
       AND COALESCE(heartbeat_at, updated_at) <=
           (clock_timestamp() AT TIME ZONE 'UTC')
           - make_interval(secs => :stale_after)
     ORDER BY COALESCE(heartbeat_at, updated_at), document_id
     LIMIT :limit
    """
)

_CLAIM_SQL = text(
    """
    SELECT d.id,
           d.tenant_id,
           d.upload_status::text AS upload_status,
           d.document_type::text AS document_type,
           d.document_metadata,
           d.version,
           (
               SELECT r.revision_id
                 FROM document_revisions r
                WHERE r.document_id = d.id
                  AND r.tenant_id = d.tenant_id
                  AND r.valid_to IS NULL
                ORDER BY r.rev_no DESC
                LIMIT 1
           ) AS current_revision_id,
           EXISTS (
               SELECT 1
                 FROM review_items ri
                WHERE ri.document_id = d.id
                  AND ri.tenant_id = d.tenant_id
                  AND ri.current_status::text IN (
                      'PENDING_REVIEW_REQUIRED',
                      'PENDING_REVIEW_CONDITIONAL',
                      'ESCALATED'
                  )
           ) AS hitl_pending
      FROM documents d
      JOIN system_recovery.document_work_index recovery
        ON recovery.document_id = d.id
       AND recovery.tenant_id = d.tenant_id
     WHERE d.id = CAST(:document_id AS uuid)
       AND d.tenant_id = CAST(:tenant_id AS uuid)
       AND d.upload_status::text IN (:status_parsing, :status_analysis_pending)
       AND recovery.upload_status = d.upload_status::text
       AND COALESCE(recovery.heartbeat_at, recovery.updated_at) <=
           (clock_timestamp() AT TIME ZONE 'UTC')
           - make_interval(secs => :stale_after)
     FOR UPDATE OF d, recovery SKIP LOCKED
    """
)

_RECORD_ATTEMPT_SQL = text(
    """
    UPDATE documents
       SET document_metadata =
               COALESCE(document_metadata, '{}'::jsonb)
               || jsonb_build_object(
                    'processing_recovery',
                    CAST(:recovery AS jsonb)
                  ),
           updated_at = clock_timestamp()
     WHERE id = CAST(:document_id AS uuid)
       AND tenant_id = CAST(:tenant_id AS uuid)
    """
)

_RENEW_RECOVERY_LEASE_SQL = text(
    """
    UPDATE system_recovery.document_work_index
       SET heartbeat_at = clock_timestamp() AT TIME ZONE 'UTC'
     WHERE document_id = CAST(:document_id AS uuid)
       AND tenant_id = CAST(:tenant_id AS uuid)
       AND upload_status = :expected_status
    """
)


# Any N4 run for the document (any generation) is evidence of provider activity
# whose billing may be unreconciled; same conservative rule as the manual
# N4-only enqueue recovery (``n4_only_enqueue_recovery._ANY_N4_RUN``).
_N4_HISTORY_SQL = text(
    """
    SELECT EXISTS (
        SELECT 1 FROM public.n4_extraction_runs r
         WHERE r.tenant_id = CAST(:tenant_id AS uuid)
           AND r.document_id = CAST(:document_id AS uuid)
    )
    """
)

_N4_LEDGER_PRESENT_SQL = text("SELECT to_regclass('public.n4_extraction_runs') IS NOT NULL")

_MARK_RETRYABLE_FAILURE_SQL = text(
    """
    UPDATE documents
       SET upload_status = CAST('error' AS document_status),
           parsing_error = :error_message,
           document_metadata =
               COALESCE(document_metadata, '{}'::jsonb)
               || jsonb_build_object(
                    'processing_recovery',
                    CAST(:recovery AS jsonb)
                  ),
           updated_at = clock_timestamp()
     WHERE id = CAST(:document_id AS uuid)
       AND tenant_id = CAST(:tenant_id AS uuid)
    """
)


class RecoveryAction(StrEnum):
    SKIP = "skip"
    REQUEUE_INGESTION = "requeue_ingestion"
    REQUEUE_ANALYSIS = "requeue_analysis"
    FAIL_RETRYABLE = "fail_retryable"


def classify_stale_document(
    *,
    status: DocumentStatus,
    hitl_pending: bool,
    attempts: int,
    rag_outcome: str | None,
) -> RecoveryAction:
    """Return the bounded recovery action for one revalidated stale document."""
    if hitl_pending:
        return RecoveryAction.SKIP
    if status not in {
        DocumentStatus.PARSING,
        DocumentStatus.PARSED_PENDING_ANALYSIS,
    }:
        return RecoveryAction.SKIP
    if rag_outcome == RagIngestionOutcome.MISCONFIGURED.value:
        return RecoveryAction.FAIL_RETRYABLE
    if attempts >= MAX_RECOVERY_ATTEMPTS:
        return RecoveryAction.FAIL_RETRYABLE
    if status is DocumentStatus.PARSING:
        return RecoveryAction.REQUEUE_INGESTION
    return RecoveryAction.REQUEUE_ANALYSIS


def n4_marked_work_is_safe_to_replay(
    *,
    status: DocumentStatus,
    marker: dict[str, Any],
    has_n4_history: bool,
) -> bool:
    """Whether an expired-lease ``n4_only_pilot`` document may be re-run.

    The marker exists so the pilot can never (a) fall back onto the full
    N4 -> N12 route and (b) re-bill N4 or replay ingestion side effects after
    an unknown outcome. Recovery therefore keeps both guarantees:

    - ANALYSIS stage: replay only while the marker is still ``QUEUED`` AND no
      N4 run exists for the document. A run row means the provider may have
      been called, so a replay could double-bill: manual review instead. The
      replay is dispatched to the N4-only task, never the full analysis task.
    - INGESTION stage: replay only when the effects guard is still
      ``ADOPTED_BEFORE_EFFECTS`` (the previous attempt died before any
      external call: R2/parser/embeddings/N1/N2/N4). ``EFFECTS_MAY_HAVE_OCCURRED``
      or a missing guard fails closed.
    """
    if marker.get("state") != N4_PILOT_QUEUED_STATE:
        return False
    if status is DocumentStatus.PARSED_PENDING_ANALYSIS:
        return not has_n4_history
    if status is DocumentStatus.PARSING:
        guard = marker.get(GUARD_KEY)
        return isinstance(guard, dict) and guard.get("state") == BEFORE_EFFECTS
    return False


async def _has_n4_history(session: Any, *, tenant_id: UUID, document_id: UUID) -> bool:
    """True when the document may already have N4 provider activity.

    Fails closed: if the ledger table cannot be queried (not migrated), absence
    of N4 history is unprovable, so the answer is "assume history".
    """
    if not (await session.execute(_N4_LEDGER_PRESENT_SQL)).scalar():
        return True
    return bool(
        (
            await session.execute(
                _N4_HISTORY_SQL,
                {"tenant_id": str(tenant_id), "document_id": str(document_id)},
            )
        ).scalar()
    )


def recovery_attempts_for(
    metadata: dict[str, Any] | None,
    *,
    stage: DocumentStatus,
    generation: str,
) -> int:
    """Read attempts only when they belong to this exact stage/generation."""
    raw = (metadata or {}).get(RECOVERY_METADATA_KEY)
    if not isinstance(raw, dict):
        return 0
    if raw.get("stage") != stage.value or raw.get("generation") != generation:
        return 0
    attempts = raw.get("attempts", 0)
    return attempts if isinstance(attempts, int) and attempts >= 0 else 0


def _carried_original_error(metadata: dict[str, Any]) -> str | None:
    raw = metadata.get(RECOVERY_METADATA_KEY)
    value = raw.get("original_error") if isinstance(raw, dict) else None
    return value if isinstance(value, str) and value else None


def _metadata_error(metadata: dict[str, Any]) -> str | None:
    failure = metadata.get("processing_failure")
    if isinstance(failure, dict) and failure.get("error_class"):
        return str(failure["error_class"])
    message = metadata.get("analysis_failure_message")
    return message if isinstance(message, str) and message else None


def _generation(*, version: int, revision_id: UUID | None) -> str:
    return f"v{version}:{revision_id if revision_id is not None else 'legacy'}"


def _recovery_payload(
    *,
    stage: DocumentStatus,
    generation: str,
    attempts: int,
    outcome: str,
    reason: str | None = None,
    original_error: str | None = None,
) -> str:
    payload: dict[str, object] = {
        "stage": stage.value,
        "generation": generation,
        "attempts": attempts,
        "outcome": outcome,
    }
    if reason is not None:
        payload["reason"] = reason
    if original_error:
        payload["original_error"] = original_error[:ORIGINAL_ERROR_MAX_CHARS]
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


async def _sweep_async(
    batch_size: int = DEFAULT_BATCH_SIZE,
    stale_after_seconds: int = DEFAULT_STALE_AFTER_SECONDS,
    *,
    session_factory: Any = None,
    ingestion_task: Any = None,
    analysis_task: Any = None,
    pilot_analysis_task: Any = None,
) -> dict[str, int | str]:
    """Run one bounded cross-tenant scan and tenant-scoped recovery pass."""
    if session_factory is None:
        from src.core.database import init_db

        result = init_db()
        if asyncio.iscoroutine(result):
            await result
        session_factory = _production_session

    if ingestion_task is None or analysis_task is None:
        from src.core.tasks.ingestion_tasks import (
            process_document_analysis_async,
            process_document_async,
        )

        ingestion_task = ingestion_task or process_document_async
        analysis_task = analysis_task or process_document_analysis_async

    async with session_factory(None) as session:
        rows = (
            await session.execute(
                _SCAN_SQL,
                {
                    "status_parsing": DocumentStatus.PARSING.value,
                    "status_analysis_pending": DocumentStatus.PARSED_PENDING_ANALYSIS.value,
                    "stale_after": stale_after_seconds,
                    "limit": batch_size,
                },
            )
        ).all()

    requeued_ingestion = 0
    requeued_analysis = 0
    failed_retryable = 0
    skipped_hitl = 0
    skipped_race = 0
    enqueue_failed = 0
    pilot_manual_review_count = 0
    pilot_recovered = 0

    for candidate in rows:
        tenant_id = UUID(str(candidate.tenant_id))
        document_id = UUID(str(candidate.id))
        dispatch: (
            tuple[RecoveryAction, UUID | None, processing_authority.ProcessingAuthority, bool]
            | None
        ) = None

        async with session_factory(tenant_id) as session:
            row = (
                await session.execute(
                    _CLAIM_SQL,
                    {
                        "document_id": str(document_id),
                        "tenant_id": str(tenant_id),
                        "status_parsing": DocumentStatus.PARSING.value,
                        "status_analysis_pending": (
                            DocumentStatus.PARSED_PENDING_ANALYSIS.value
                        ),
                        "stale_after": stale_after_seconds,
                    },
                )
            ).one_or_none()
            if row is None:
                skipped_race += 1
                continue

            status = DocumentStatus(str(row.upload_status))
            metadata = dict(row.document_metadata or {})
            current_revision_id = (
                UUID(str(row.current_revision_id))
                if row.current_revision_id is not None
                else None
            )
            generation = _generation(
                version=int(row.version),
                revision_id=current_revision_id,
            )
            attempts = recovery_attempts_for(
                metadata,
                stage=status,
                generation=generation,
            )
            rag_outcome = metadata.get("rag_ingestion_outcome")
            action = classify_stale_document(
                status=status,
                hitl_pending=bool(row.hitl_pending),
                attempts=attempts,
                rag_outcome=str(rag_outcome) if rag_outcome is not None else None,
            )

            if is_analysis_excluded(str(row.document_type) if row.document_type is not None else None):
                # PC-2b.3: a WBS source is never ingestion or analysis work.
                action = RecoveryAction.SKIP
            # An explicitly scoped N4-only research pilot is never resumed onto
            # the full N4 -> N12 route, and never replayed where that could
            # duplicate provider billing or ingestion side effects. It IS
            # recovered (same fenced claim, same attempt budget) when the
            # durable evidence proves nothing external happened; otherwise it
            # fails visibly for manual review rather than staying PARSING.
            pilot_marker = metadata.get(N4_PILOT_MARKER_KEY)
            pilot_marked = isinstance(pilot_marker, dict)
            pilot_manual_review = False
            if isinstance(pilot_marker, dict) and action in (
                RecoveryAction.REQUEUE_INGESTION,
                RecoveryAction.REQUEUE_ANALYSIS,
            ):
                has_n4_history = False
                if status is DocumentStatus.PARSED_PENDING_ANALYSIS:
                    has_n4_history = await _has_n4_history(
                        session, tenant_id=tenant_id, document_id=document_id
                    )
                if not n4_marked_work_is_safe_to_replay(
                    status=status, marker=pilot_marker, has_n4_history=has_n4_history
                ):
                    action = RecoveryAction.FAIL_RETRYABLE
                    pilot_manual_review = True
            elif pilot_marked and action is RecoveryAction.FAIL_RETRYABLE:
                pilot_manual_review = True
            if action is RecoveryAction.SKIP:
                if bool(row.hitl_pending):
                    skipped_hitl += 1
                else:
                    skipped_race += 1
                continue

            stage = (
                ProcessingStage.INGESTION
                if status is DocumentStatus.PARSING
                else ProcessingStage.ANALYSIS
            )

            if action is RecoveryAction.FAIL_RETRYABLE:
                # #711: only work nobody validly owns may be failed; a live
                # owner (valid DB lease) is never overwritten.
                if not await processing_authority.recovery_may_fail(
                    session, tenant_id=tenant_id, document_id=document_id, stage=stage
                ):
                    await session.rollback()
                    skipped_race += 1
                    continue
                reason = (
                    "n4_only_manual_review_required"
                    if pilot_manual_review
                    else "configuration_required"
                    if rag_outcome == RagIngestionOutcome.MISCONFIGURED.value
                    else "attempts_exhausted"
                )
                # Keep the cause: the error an attempt recorded before recovery
                # gave up is never replaced by the generic exhaustion message.
                original_error = (
                    _carried_original_error(metadata)
                    or await processing_authority.last_recorded_error(
                        session, tenant_id=tenant_id, document_id=document_id
                    )
                    or _metadata_error(metadata)
                )
                error_message = (
                    N4_MANUAL_REVIEW_MESSAGE
                    if pilot_manual_review
                    else "Analysis provider configuration requires attention before retry."
                    if reason == "configuration_required"
                    else "Automatic processing recovery exhausted; retry is available."
                )
                if original_error and reason == "attempts_exhausted":
                    error_message = (
                        f"{error_message} Original error: "
                        f"{original_error[:ORIGINAL_ERROR_MAX_CHARS]}"
                    )
                await session.execute(
                    _MARK_RETRYABLE_FAILURE_SQL,
                    {
                        "document_id": str(document_id),
                        "tenant_id": str(tenant_id),
                        "error_message": error_message,
                        "recovery": _recovery_payload(
                            stage=status,
                            generation=generation,
                            attempts=attempts,
                            outcome=RecoveryAction.FAIL_RETRYABLE.value,
                            reason=reason,
                            original_error=original_error,
                        ),
                    },
                )
                await processing_authority.fail_unowned(
                    session,
                    tenant_id=tenant_id,
                    document_id=document_id,
                    outcome=RecoveryAction.FAIL_RETRYABLE.value,
                    error=error_message,
                )
                failed_retryable += 1
                if pilot_manual_review:
                    pilot_manual_review_count += 1
                continue

            # #711: take over only when nobody validly owns the work (DB
            # clock). The claim mints a new attempt + fence (CLAIMED) that is
            # passed to exactly one replacement task, which adopts it once.
            claimed = await processing_authority.claim_for_recovery(
                session,
                tenant_id=tenant_id,
                document_id=document_id,
                stage=stage,
                revision_id=current_revision_id,
            )
            if claimed is None:
                await session.rollback()
                skipped_race += 1
                continue

            next_attempt = attempts + 1
            await session.execute(
                _RECORD_ATTEMPT_SQL,
                {
                    "document_id": str(document_id),
                    "tenant_id": str(tenant_id),
                    "recovery": _recovery_payload(
                        stage=status,
                        generation=generation,
                        attempts=next_attempt,
                        outcome=action.value,
                        original_error=_carried_original_error(metadata)
                        or await processing_authority.last_recorded_error(
                            session, tenant_id=tenant_id, document_id=document_id
                        ),
                    ),
                },
            )
            # Acquire a fresh recovery lease before committing and dispatching.
            # The document trigger intentionally preserves heartbeat while the
            # status is unchanged; without this explicit renewal another beat
            # tick could immediately reclaim the same stale candidate before
            # the replacement worker emits its first heartbeat.
            await session.execute(
                _RENEW_RECOVERY_LEASE_SQL,
                {
                    "document_id": str(document_id),
                    "tenant_id": str(tenant_id),
                    "expected_status": status.value,
                },
            )
            dispatch = (action, current_revision_id, claimed, pilot_marked)

        if dispatch is None:
            continue

        action, current_revision_id, claimed, pilot_marked = dispatch
        try:
            if action is RecoveryAction.REQUEUE_INGESTION:
                ingestion_kwargs: dict[str, Any] = {
                    "document_id": str(document_id),
                    "revision_id": (
                        str(current_revision_id) if current_revision_id is not None else None
                    ),
                    "authority": claimed.to_message(),
                }
                if pilot_marked:
                    # The pilot's ingestion pins the generation the claim minted.
                    ingestion_kwargs["generation"] = claimed.generation
                ingestion_task.apply_async(kwargs=ingestion_kwargs, queue=QUEUE_INGESTION)
                requeued_ingestion += 1
            else:
                analysis_kwargs: dict[str, Any] = {
                    "tenant_id": str(tenant_id),
                    "document_id": str(document_id),
                    "authority": claimed.to_message(),
                }
                target_task = analysis_task
                if pilot_marked:
                    # Never the full N4 -> N12 task for a pilot document.
                    from src.core.tasks.ingestion_tasks import (
                        process_document_n4_only_pilot_async,
                    )

                    target_task = pilot_analysis_task or process_document_n4_only_pilot_async
                    analysis_kwargs["generation"] = claimed.generation
                target_task.apply_async(kwargs=analysis_kwargs, queue=QUEUE_ANALYSIS)
                requeued_analysis += 1
            if pilot_marked:
                pilot_recovered += 1
        except Exception:
            enqueue_failed += 1
            logger.exception(
                "document_recovery_enqueue_failed",
                document_id=str(document_id),
                tenant_id=str(tenant_id),
                action=action.value,
            )

    return {
        "status": "ok",
        "scanned": len(rows),
        "requeued_ingestion": requeued_ingestion,
        "requeued_analysis": requeued_analysis,
        "failed_retryable": failed_retryable,
        "skipped_hitl": skipped_hitl,
        "skipped_race": skipped_race,
        "enqueue_failed": enqueue_failed,
        "pilot_recovered": pilot_recovered,
        "pilot_manual_review": pilot_manual_review_count,
    }


@asynccontextmanager
async def _production_session(tenant_id: UUID | None) -> Any:
    from src.core.database import get_raw_session

    async with get_raw_session() as session:
        if tenant_id is not None:
            await session.execute(
                text("SELECT set_config('app.current_tenant', :tenant, true)"),
                {"tenant": str(tenant_id)},
            )
        yield session
        await session.commit()


@celery_app.task(name="documents.reconcile_stale_processing", bind=True)
def reconcile_stale_processing(
    self: Any,
    batch_size: int = DEFAULT_BATCH_SIZE,
    stale_after_seconds: int = DEFAULT_STALE_AFTER_SECONDS,
) -> dict[str, int | str]:
    _ = self
    return run_async_db_task(
        _sweep_async(
            batch_size=batch_size,
            stale_after_seconds=stale_after_seconds,
        )
    )
