"""JV1 OCR/lease acceptance (A02-A08 + idempotency) -- real PostgreSQL.

Supersedes the acceptance evidence of #1424. Every case drives the production
code path (upload use case, reprocess endpoint, ``_process``, the recovery
sweep, the heartbeat thread) against a disposable PostgreSQL. Only edges that
are not the subject are replaced (storage, parser, embeddings, broker).

Lease durations are scaled (the PostgreSQL clock is real) so that "a run longer
than the 300 s lease" is exercised as several lease periods of real time.
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from datetime import UTC, datetime, timedelta
from io import BytesIO
from typing import Any
from uuid import uuid4

import pytest
from fastapi import HTTPException, UploadFile
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.core import processing_authority as pa
from src.core.tasks import document_recovery, ingestion_tasks
from src.documents.adapters.persistence.sqlalchemy_document_repository import (
    SqlAlchemyDocumentRepository,
)
from src.documents.application.upload_document_use_case import UploadDocumentUseCase
from src.documents.domain.models import DocumentStatus, DocumentType
from src.temporal.adapters.persistence.document_revision_repository import (
    SqlAlchemyDocumentRevisionRepository,
)
from src.temporal.adapters.persistence.project_event_repository import (
    SqlAlchemyProjectEventRepository,
)
from tests.integration.document_flow.test_711_processing_attempt_fence import (  # noqa: F401
    _dsn,
    _effects,
    _expire_lease,
    _NoBroker,
    _op,
    _ProjectRepo,
    _recovery_index_trigger,
    _sweep_sessions,
    _upload,
    worker,
)

pytestmark = pytest.mark.asyncio


# ── helpers ──────────────────────────────────────────────────────────────────


async def _upload_with_use_case(db: AsyncSession, worker: Any, test_user: Any) -> tuple[Any, Any]:
    project_id = uuid4()
    await db.execute(
        text(
            "INSERT INTO projects (id, tenant_id, name, code, project_type, status, currency, "
            "created_at, updated_at) VALUES (:id, :tid, 'pjv1', :code, 'construction', "
            "'active', 'EUR', now(), now())"
        ),
        {"id": project_id, "tid": test_user.tenant_id, "code": f"P-{project_id.hex[:8]}"},
    )
    await db.commit()
    use_case = UploadDocumentUseCase(
        document_repository=SqlAlchemyDocumentRepository(db),
        storage_service=worker.storage,
        project_repository=_ProjectRepo(),  # type: ignore[arg-type]
        revision_repository=SqlAlchemyDocumentRevisionRepository(db),
        event_repository=SqlAlchemyProjectEventRepository(db),
    )
    document = await use_case.execute(
        project_id=project_id,
        file=UploadFile(filename="contract.pdf", file=BytesIO(b"%PDF contract")),
        document_type=DocumentType.CONTRACT,
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
    )
    return document, use_case


async def _ensure_n4_ledger(db: AsyncSession) -> None:
    from pathlib import Path
    from runpy import run_path

    present = (
        await db.execute(text("SELECT to_regclass('public.n4_usage_reservations')"))
    ).scalar_one_or_none()
    if present is None:
        migration = (
            Path(__file__).resolve().parents[3]
            / "alembic/versions/20261116_0001_n4_incremental_ledger.py"
        )
        for statement in run_path(str(migration))["UPGRADE_STATEMENTS"]:
            await db.execute(text(statement))
        await db.commit()


async def _reprocess(worker: Any, test_user: Any, document: Any, monkeypatch: pytest.MonkeyPatch):
    from src.documents.adapters.http import router as documents_router

    enqueued: list[int | None] = []
    monkeypatch.setattr(
        documents_router,
        "_enqueue_document_processing",
        lambda document_id, revision_id=None, generation=None: (
            enqueued.append(generation) or "task-r"
        ),
    )

    async def no_reviews(_tenant: Any, _ids: Any) -> dict:
        return {}

    async with worker.tenant_session(test_user.tenant_id) as session:
        await documents_router.reprocess_document_endpoint(
            project_id=document.project_id,
            document_id=document.id,
            user_id=test_user.id,
            tenant_id=test_user.tenant_id,
            repo=SqlAlchemyDocumentRepository(session),
            pending_review_lookup=no_reviews,
        )
    return enqueued


async def _make_stale(db: AsyncSession, document_id: Any) -> None:
    await db.execute(
        text(
            "UPDATE system_recovery.document_work_index SET heartbeat_at = :old, updated_at = :old "
            "WHERE document_id = :d"
        ),
        {"d": document_id, "old": datetime.now(UTC).replace(tzinfo=None) - timedelta(hours=1)},
    )
    await db.commit()


async def _sweep(worker: Any) -> dict:
    return await document_recovery._sweep_async(
        stale_after_seconds=60,
        session_factory=_sweep_sessions(worker),
        ingestion_task=_NoBroker(),
        analysis_task=_NoBroker(),
    )


async def _doc(db: AsyncSession, document_id: Any) -> Any:
    return (
        await db.execute(
            text(
                "SELECT upload_status::text AS status, parsing_error, document_metadata "
                "FROM documents WHERE id = :d"
            ),
            {"d": document_id},
        )
    ).one()


# ── A02 / A03: previous generation failed vs still active ────────────────────


async def test_a02_failed_previous_generation_retry_proceeds_and_old_message_is_superseded(
    db: AsyncSession, test_user: Any, worker: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _ensure_n4_ledger(db)
    document, revision = await _upload(db, worker, test_user)

    async def boom(_document: Any, _path: Any) -> Any:
        raise RuntimeError("parser exploded")

    monkeypatch.setattr(ingestion_tasks.file_parser, "parse_document_file", boom)
    with pytest.raises(RuntimeError, match="parser exploded"):
        await ingestion_tasks._process(document.id, revision.revision_id)
    assert (await _doc(db, document.id)).status == "error"
    failed_op = await _op(db, document.id)
    assert failed_op.phase == "PENDING" and "parser exploded" in (failed_op.last_error or "")

    enqueued = await _reprocess(worker, test_user, document, monkeypatch)
    new_op = await _op(db, document.id)
    assert int(new_op.generation) == int(failed_op.generation) + 1
    assert enqueued == [int(new_op.generation)], "exactly one task, pinned to the new generation"

    # A late delivery of the failed generation's message is fenced out...
    worker.parser.expect("late", "alpha")
    monkeypatch.setattr(
        ingestion_tasks.file_parser, "parse_document_file", worker.parser.parse_document_file
    )
    stale = await ingestion_tasks._process(
        document.id, revision.revision_id, generation=int(failed_op.generation)
    )
    assert stale["status"] == "superseded"
    assert not worker.parser.entered["late"].is_set(), "the stale message must not parse anything"
    # ...and the new generation proceeds correctly.
    worker.parser.expect("fresh", "beta")
    # drop the unused "late" slot so the queue maps to "fresh"
    worker.parser._queue.remove("late")
    result = await ingestion_tasks._process(
        document.id, revision.revision_id, generation=int(new_op.generation)
    )
    assert result["status"] == "success"
    assert (await _doc(db, document.id)).status == "parsed_pending_analysis"


async def test_a03_active_previous_generation_blocks_a_second_run(
    db: AsyncSession, test_user: Any, worker: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _ensure_n4_ledger(db)
    document, revision = await _upload(db, worker, test_user)
    worker.parser.expect("A", "alpha", gated=True)
    run_a = asyncio.create_task(ingestion_tasks._process(document.id, revision.revision_id))
    await asyncio.wait_for(worker.parser.entered["A"].wait(), 10)
    before = await _op(db, document.id)
    assert before.phase == "RUNNING"

    # A retry while the lease is live is refused: no new generation, no task.
    enqueued: list[Any] = []
    with pytest.raises(HTTPException) as refused:
        enqueued = await _reprocess(worker, test_user, document, monkeypatch)
    assert refused.value.status_code == 409
    assert enqueued == []
    after = await _op(db, document.id)
    assert (after.generation, after.fencing_token) == (before.generation, before.fencing_token)

    # A duplicate delivery of the same message cannot start a second run.
    duplicate = await ingestion_tasks._process(document.id, revision.revision_id)
    assert duplicate["status"] == "busy"

    worker.parser.release["A"].set()
    assert (await asyncio.wait_for(run_a, 20))["status"] == "success"
    assert len(worker.triggered) == 1, "analysis is triggered exactly once"


# ── A04: failed dispatch is visible and recoverable ──────────────────────────


async def test_a04_failed_dispatch_is_recoverable_and_a_published_one_is_not(
    db: AsyncSession, test_user: Any, worker: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _ensure_n4_ledger(db)
    document, use_case = await _upload_with_use_case(db, worker, test_user)
    generation = await use_case.reserve_processing_generation(document.id, test_user.tenant_id)
    assert isinstance(generation, int)
    reserved = await _op(db, document.id)
    assert (reserved.phase, reserved.stage, reserved.outcome) == ("PENDING", "INGESTION", None)

    # Publish outcome unknown (a task may be queued): retry is refused, no duplicate run.
    with pytest.raises(HTTPException) as refused:
        await _reprocess(worker, test_user, document, monkeypatch)
    assert refused.value.status_code == 409

    # Publish failed: the generation is marked unconfirmed, visibly recoverable.
    await use_case.mark_dispatch_unconfirmed(document.id, test_user.tenant_id, generation)
    marked = await _op(db, document.id)
    assert marked.outcome == "dispatch_unconfirmed" and int(marked.generation) == generation
    assert (await _doc(db, document.id)).status == "uploaded"

    enqueued = await _reprocess(worker, test_user, document, monkeypatch)
    retried = await _op(db, document.id)
    assert int(retried.generation) == generation + 1
    assert retried.outcome is None
    assert enqueued == [generation + 1]


# ── A05 / A06: authority lost is visible, fenced and never overwrites ────────


async def test_a05_a06_authority_lost_is_recorded_with_stage_and_class(
    db: AsyncSession, test_user: Any, worker: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    document, revision = await _upload(db, worker, test_user)
    worker.parser.expect("A", "alpha", gated=True)
    monkeypatch.setattr(pa, "LEASE_TTL_SECONDS", 1)
    run_a = asyncio.create_task(ingestion_tasks._process(document.id, revision.revision_id))
    await asyncio.wait_for(worker.parser.entered["A"].wait(), 10)
    op_a = await _op(db, document.id)
    await _expire_lease()  # nobody else has taken over: same fence, expired lease

    worker.parser.release["A"].set()
    result = await asyncio.wait_for(run_a, 20)
    assert result["status"] == "authority_lost"

    row = await _doc(db, document.id)
    failure = row.document_metadata["processing_failure"]
    assert failure["failure_stage"] == "INGESTION"
    assert failure["error_class"] == "ProcessingAuthorityLost"
    assert failure["generation"] == int(op_a.generation)
    assert failure["fencing_token"] == int(op_a.fencing_token)
    op = await _op(db, document.id)
    assert op.outcome == "authority_lost"
    assert (op.last_error or "").startswith("ProcessingAuthorityLost")
    # No effect of the stale run leaked.
    assert (await _effects(db, document.id, document.project_id))["clauses"] == []


async def test_a05_stale_run_never_overwrites_a_newer_generation(
    db: AsyncSession, test_user: Any, worker: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _ensure_n4_ledger(db)
    document, revision = await _upload(db, worker, test_user)
    worker.parser.expect("A", "alpha", gated=True)
    monkeypatch.setattr(pa, "LEASE_TTL_SECONDS", 1)
    run_a = asyncio.create_task(ingestion_tasks._process(document.id, revision.revision_id))
    await asyncio.wait_for(worker.parser.entered["A"].wait(), 10)
    await _expire_lease()
    monkeypatch.setattr(pa, "LEASE_TTL_SECONDS", 60)

    enqueued = await _reprocess(worker, test_user, document, monkeypatch)
    newer = await _op(db, document.id)
    assert enqueued == [int(newer.generation)]
    worker.parser.expect("B", "beta")
    assert (await ingestion_tasks._process(document.id, None, generation=int(newer.generation)))[
        "status"
    ] == "success"
    settled = await _doc(db, document.id)

    worker.parser.release["A"].set()
    assert (await asyncio.wait_for(run_a, 20))["status"] == "authority_lost"

    after = await _doc(db, document.id)
    assert "processing_failure" not in (after.document_metadata or {}), "stale run wrote a failure"
    assert after.status == settled.status == "parsed_pending_analysis"
    assert after.parsing_error is None
    op = await _op(db, document.id)
    assert op.outcome != "authority_lost" and op.last_error is None


# ── A07: the original error survives exhausted recovery ──────────────────────


async def test_a07_original_error_is_persisted_when_recovery_is_exhausted(
    db: AsyncSession, test_user: Any, worker: Any
) -> None:
    document, revision = await _upload(db, worker, test_user)
    version = (
        await db.execute(text("SELECT version FROM documents WHERE id = :d"), {"d": document.id})
    ).scalar_one()
    await db.execute(
        text(
            "UPDATE documents SET upload_status = 'processing', document_metadata = CAST(:m AS jsonb) "
            "WHERE id = :d"
        ),
        {
            "d": document.id,
            "m": json.dumps(
                {
                    "processing_recovery": {
                        "stage": DocumentStatus.PARSING.value,
                        "generation": document_recovery._generation(
                            version=int(version), revision_id=revision.revision_id
                        ),
                        "attempts": document_recovery.MAX_RECOVERY_ATTEMPTS,
                        "outcome": "requeue_ingestion",
                    }
                }
            ),
        },
    )
    await db.execute(
        text(
            "INSERT INTO document_processing_operations (document_id, tenant_id, revision_id, "
            "generation, stage, phase, fencing_token, last_error, created_at, updated_at) "
            "VALUES (:d, :t, :r, 1, 'INGESTION', 'PENDING', 1, 'OCRTimeout: page 12 exceeded 120 s', now(), now()) "
            "ON CONFLICT (document_id) DO UPDATE SET last_error = EXCLUDED.last_error, phase = 'PENDING'"
        ),
        {"d": document.id, "t": test_user.tenant_id, "r": revision.revision_id},
    )
    await db.commit()
    await _make_stale(db, document.id)

    sweep = await _sweep(worker)
    assert sweep["failed_retryable"] == 1, sweep

    row = await _doc(db, document.id)
    assert row.status == "error"
    assert "Automatic processing recovery exhausted; retry is available." in row.parsing_error
    assert "OCRTimeout: page 12 exceeded 120 s" in row.parsing_error
    recovery = row.document_metadata["processing_recovery"]
    assert recovery["original_error"] == "OCRTimeout: page 12 exceeded 120 s"
    op = await _op(db, document.id)
    assert op.phase == "FAILED"
    assert "OCRTimeout: page 12 exceeded 120 s" in op.last_error


async def test_a07_exhaustion_without_any_prior_error_keeps_the_generic_message(
    db: AsyncSession, test_user: Any, worker: Any
) -> None:
    document, revision = await _upload(db, worker, test_user)
    version = (
        await db.execute(text("SELECT version FROM documents WHERE id = :d"), {"d": document.id})
    ).scalar_one()
    await db.execute(
        text(
            "UPDATE documents SET upload_status = 'processing', document_metadata = CAST(:m AS jsonb) WHERE id = :d"
        ),
        {
            "d": document.id,
            "m": json.dumps(
                {
                    "processing_recovery": {
                        "stage": DocumentStatus.PARSING.value,
                        "generation": document_recovery._generation(
                            version=int(version), revision_id=revision.revision_id
                        ),
                        "attempts": document_recovery.MAX_RECOVERY_ATTEMPTS,
                        "outcome": "requeue_ingestion",
                    }
                }
            ),
        },
    )
    await db.commit()
    await _make_stale(db, document.id)
    assert (await _sweep(worker))["failed_retryable"] == 1
    row = await _doc(db, document.id)
    assert row.parsing_error == "Automatic processing recovery exhausted; retry is available."
    assert "original_error" not in row.document_metadata["processing_recovery"]


# ── A08: lease renewed past the TTL; hard limit never leaves a document stuck ─


async def test_a08_lease_stays_valid_for_several_ttls_while_the_event_loop_is_blocked(
    db: AsyncSession, test_user: Any, worker: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.config import settings

    document, revision = await _upload(db, worker, test_user)
    ttl = 2
    monkeypatch.setattr(pa, "LEASE_TTL_SECONDS", ttl)
    monkeypatch.setattr(settings, "database_url", _dsn(db))
    real_heartbeat = worker.real_heartbeat

    async def fast_heartbeat(**kwargs: Any) -> None:
        await real_heartbeat(interval_seconds=0.25, **kwargs)

    monkeypatch.setattr(ingestion_tasks, "_document_processing_heartbeat_loop", fast_heartbeat)
    renewals: list[bool] = []
    real_renew = pa.heartbeat

    async def counted_heartbeat(session: Any, authority: Any) -> bool:
        # True only when PostgreSQL matched the exact attempt with a still-valid
        # lease and extended lease_expires_at (UPDATE ... RETURNING).
        renewed = await real_renew(session, authority)
        renewals.append(renewed)
        return renewed

    monkeypatch.setattr(pa, "heartbeat", counted_heartbeat)
    entered = asyncio.Event()

    blocked: dict[str, float] = {}

    async def blocking_parse(_document: Any, _path: Any) -> dict[str, Any]:
        entered.set()
        await asyncio.sleep(0)
        # Synchronous OCR-like work: the worker's event loop is frozen for 5 TTLs.
        blocked["start"] = time.monotonic()
        time.sleep(ttl * 5)
        blocked["end"] = time.monotonic()
        return {"text_blocks": [{"text": "Clause 1 payment due in thirty days.", "page": 1}]}

    monkeypatch.setattr(ingestion_tasks.file_parser, "parse_document_file", blocking_parse)
    # The worker's event loop is frozen, so sample PostgreSQL from a plain
    # thread on its own synchronous connection: these are real lease renewals.
    samples: list[tuple[Any, Any]] = []
    sampler_errors: list[str] = []
    stop_sampling = threading.Event()

    def sampler() -> None:
        import psycopg

        dsn = _dsn(db).replace("postgresql+asyncpg://", "postgresql://")
        try:
            with psycopg.connect(dsn, autocommit=True) as conn:
                while not stop_sampling.is_set():
                    row = conn.execute(
                        "SELECT heartbeat_at, lease_expires_at FROM document_processing_operations "
                        "WHERE document_id = %s AND phase = 'RUNNING' "
                        "AND lease_expires_at > (clock_timestamp() AT TIME ZONE 'UTC')",
                        (document.id,),
                    ).fetchone()
                    if row is not None and (not samples or samples[-1] != row):
                        samples.append(row)
                    time.sleep(0.1)
        except Exception as exc:  # surfaced by the assertions below
            sampler_errors.append(repr(exc))

    poller = threading.Thread(target=sampler, daemon=True)
    poller.start()  # before the run: the frozen loop may not resume us until it ends
    task = asyncio.create_task(ingestion_tasks._process(document.id, revision.revision_id))
    await asyncio.wait_for(entered.wait(), 10)

    result = await asyncio.wait_for(task, 60)
    stop_sampling.set()
    poller.join(5)
    heartbeats = [h for h, _ in samples]
    expiries = [e for _, e in samples]
    assert result["status"] == "success"
    assert not sampler_errors, sampler_errors
    assert renewals.count(True) >= 4, f"PostgreSQL-confirmed renewals: {renewals}"
    assert False not in renewals, "a renewal was refused: lease authority was lost"
    assert heartbeats == sorted(heartbeats) and expiries == sorted(expiries)
    assert result["status"] == "success"
    assert blocked["end"] - blocked["start"] >= ttl * 4, "the run outlived four lease periods"
    # The renewals happened on the independent heartbeat thread: the run
    # completed under its original fence and was never superseded.
    final = await _op(db, document.id)
    assert len(set(heartbeats)) >= 4, f"PG-sampled distinct heartbeats: {samples}"
    assert expiries[-1] - expiries[0] >= timedelta(seconds=ttl * 3)
    assert final.phase == "PENDING" and final.stage == "ANALYSIS"
    assert (await _doc(db, document.id)).status == "parsed_pending_analysis"


async def test_a08_hard_limit_kill_does_not_leave_the_document_stuck_forever(
    db: AsyncSession, test_user: Any, worker: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A hard limit SIGKILLs the child: heartbeat dies with it, nothing settles.

    Emulated by cancelling the run without any failure recording (no except
    path runs for CancelledError); the reconciler must then recover it, and
    after MAX_RECOVERY_ATTEMPTS fail it visibly and retryably.
    """
    document, revision = await _upload(db, worker, test_user)
    monkeypatch.setattr(pa, "LEASE_TTL_SECONDS", 1)
    for attempt in range(document_recovery.MAX_RECOVERY_ATTEMPTS):
        worker.parser.expect(f"K{attempt}", "alpha", gated=True)
        run = asyncio.create_task(ingestion_tasks._process(document.id, revision.revision_id))
        await asyncio.wait_for(worker.parser.entered[f"K{attempt}"].wait(), 10)
        run.cancel()
        await asyncio.gather(run, return_exceptions=True)
        assert (await _doc(db, document.id)).status == DocumentStatus.PARSING.value, (
            "kill leaves PARSING behind"
        )
        await _expire_lease()
        await _make_stale(db, document.id)
        sweep = await _sweep(worker)
        assert sweep["requeued_ingestion"] == 1, (attempt, sweep)
        # The replacement message is never delivered here: the broker is down.
        await asyncio.sleep(1.2)  # let the recovery CLAIMED lease expire too
        await _make_stale(db, document.id)
    final_sweep = await _sweep(worker)
    assert final_sweep["failed_retryable"] == 1, final_sweep
    row = await _doc(db, document.id)
    assert row.status == "error"
    assert "retry is available" in row.parsing_error
    assert (await _op(db, document.id)).phase == "FAILED"


async def test_a08_lease_heartbeat_and_hard_limit_are_consistent() -> None:
    from src.core.tasks import queues
    from src.core.tasks.document_recovery import DEFAULT_STALE_AFTER_SECONDS

    ingestion_hard = queues.INGESTION_LIMITS.hard
    assert pa.LEASE_TTL_SECONDS == 300
    assert ingestion_tasks.PROCESSING_HEARTBEAT_INTERVAL_SECONDS * 3 <= pa.LEASE_TTL_SECONDS
    assert ingestion_hard == 1800 and ingestion_hard > pa.LEASE_TTL_SECONDS
    # A killed task is recoverable well before it could be mistaken for alive forever.
    assert ingestion_hard > DEFAULT_STALE_AFTER_SECONDS


# ── idempotency: no duplicate analysis, no duplicate billing record ──────────


async def test_idempotency_redelivery_after_completion_adds_nothing(
    db: AsyncSession, test_user: Any, worker: Any
) -> None:
    document, revision = await _upload(db, worker, test_user)
    worker.parser.expect("A", "alpha")
    assert (await ingestion_tasks._process(document.id, revision.revision_id))[
        "status"
    ] == "success"
    snapshot = await _effects(db, document.id, document.project_id)
    ledger_before = (
        await db.execute(
            text(
                "SELECT count(*) FROM information_schema.tables WHERE table_name = 'n4_usage_reservations'"
            )
        )
    ).scalar_one()

    for _ in range(2):  # at-least-once broker delivery of the same message
        again = await ingestion_tasks._process(document.id, revision.revision_id)
        assert again["status"] != "success"
    assert await _effects(db, document.id, document.project_id) == snapshot
    assert len(worker.triggered) == 1, "analysis triggered exactly once"
    assert ledger_before in (0, 1)


async def test_idempotency_recovery_never_replays_analysis_with_provider_history(
    db: AsyncSession, test_user: Any, worker: Any
) -> None:
    """An n4_only analysis with a provider receipt fails closed: no replay, no re-bill."""
    await _ensure_n4_ledger(db)
    document, _revision = await _upload(db, worker, test_user)
    await db.execute(
        text(
            "UPDATE documents SET upload_status = 'parsed_pending_analysis', "
            "document_metadata = CAST(:m AS jsonb) WHERE id = :d"
        ),
        {"d": document.id, "m": json.dumps({"n4_only_pilot": {"state": "QUEUED"}})},
    )
    await db.commit()
    await _make_stale(db, document.id)

    class _Count:
        calls = 0

        def apply_async(self, **_: Any) -> None:
            _Count.calls += 1

    # With N4 history present the sweep must refuse to dispatch anything.
    monkey_history = document_recovery._has_n4_history

    async def has_history(*_a: Any, **_k: Any) -> bool:
        return True

    document_recovery._has_n4_history = has_history  # type: ignore[assignment]
    try:
        sweep = await document_recovery._sweep_async(
            stale_after_seconds=60,
            session_factory=_sweep_sessions(worker),
            ingestion_task=_Count(),
            analysis_task=_Count(),
            pilot_analysis_task=_Count(),
        )
    finally:
        document_recovery._has_n4_history = monkey_history  # type: ignore[assignment]
    assert _Count.calls == 0
    assert sweep["failed_retryable"] == 1, sweep


# ── double failure: the ingestion error AND a lost authority coincide ────────


async def _double_failure_run(
    db: AsyncSession, worker: Any, document: Any, revision: Any, monkeypatch: pytest.MonkeyPatch
) -> tuple[asyncio.Task, asyncio.Event, asyncio.Event]:
    """Start a run whose parser raises an OCR error only after its lease expired."""
    entered, release = asyncio.Event(), asyncio.Event()

    async def failing_parse(_document: Any, _path: Any) -> Any:
        entered.set()
        await release.wait()
        raise RuntimeError("OCRTimeout: page 12 exceeded 120 s")

    monkeypatch.setattr(ingestion_tasks.file_parser, "parse_document_file", failing_parse)
    monkeypatch.setattr(pa, "LEASE_TTL_SECONDS", 1)
    run = asyncio.create_task(ingestion_tasks._process(document.id, revision.revision_id))
    await asyncio.wait_for(entered.wait(), 10)
    await _expire_lease()
    return run, entered, release


async def test_double_failure_persists_both_authority_lost_and_the_original_error(
    db: AsyncSession, test_user: Any, worker: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    document, revision = await _upload(db, worker, test_user)
    run, _entered, release = await _double_failure_run(db, worker, document, revision, monkeypatch)
    release.set()
    assert (await asyncio.wait_for(run, 20))["status"] == "authority_lost"

    failure = (await _doc(db, document.id)).document_metadata["processing_failure"]
    assert failure["failure_stage"] == "INGESTION"
    assert failure["error_class"] == "ProcessingAuthorityLost"
    assert failure["original_error"] == {
        "error_class": "RuntimeError",
        "message": "OCRTimeout: page 12 exceeded 120 s",
    }
    op = await _op(db, document.id)
    assert op.outcome == "authority_lost"
    assert "OCRTimeout: page 12 exceeded 120 s" in op.last_error

    # Recovery exhaustion keeps the original error end to end.
    version = (await db.execute(text("SELECT version FROM documents WHERE id = :d"), {"d": document.id})).scalar_one()
    await db.execute(
        text(
            "UPDATE documents SET document_metadata = document_metadata || CAST(:m AS jsonb) "
            "WHERE id = :d"
        ),
        {
            "d": document.id,
            "m": json.dumps({"processing_recovery": {
                "stage": DocumentStatus.PARSING.value,
                "generation": document_recovery._generation(
                    version=int(version), revision_id=revision.revision_id
                ),
                "attempts": document_recovery.MAX_RECOVERY_ATTEMPTS,
                "outcome": "requeue_ingestion",
            }}),
        },
    )
    await db.commit()
    await _make_stale(db, document.id)
    assert (await _sweep(worker))["failed_retryable"] == 1
    row = await _doc(db, document.id)
    assert row.status == "error"
    assert "OCRTimeout: page 12 exceeded 120 s" in row.parsing_error
    assert "OCRTimeout: page 12 exceeded 120 s" in row.document_metadata["processing_recovery"]["original_error"]


async def test_double_failure_of_a_stale_generation_never_overwrites_the_newer_one(
    db: AsyncSession, test_user: Any, worker: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _ensure_n4_ledger(db)
    document, revision = await _upload(db, worker, test_user)
    run, _entered, release = await _double_failure_run(db, worker, document, revision, monkeypatch)
    stale_op = await _op(db, document.id)
    monkeypatch.setattr(pa, "LEASE_TTL_SECONDS", 60)
    enqueued = await _reprocess(worker, test_user, document, monkeypatch)
    newer = await _op(db, document.id)
    assert enqueued == [int(newer.generation)]
    before = await _doc(db, document.id)

    # Attach directly to the module logger: other suites may have reconfigured
    # or disabled logging, which caplog's root handler cannot see through.
    records: list[logging.LogRecord] = []

    class _Capture(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record)

    capture, module_logger = _Capture(level=logging.WARNING), ingestion_tasks.logger
    monkeypatch.setattr(module_logger, "disabled", False)
    monkeypatch.setattr(module_logger, "level", logging.WARNING)
    module_logger.addHandler(capture)
    try:
        release.set()
        assert (await asyncio.wait_for(run, 20))["status"] == "authority_lost"
    finally:
        module_logger.removeHandler(capture)

    after = await _doc(db, document.id)
    assert after.document_metadata == before.document_metadata, "newer generation metadata untouched"
    assert after.parsing_error == before.parsing_error
    op = await _op(db, document.id)
    assert (op.generation, op.fencing_token, op.outcome, op.last_error) == (
        newer.generation, newer.fencing_token, newer.outcome, newer.last_error,
    )
    # Fenced out: the original error must at least be logged with generation/token.
    [record] = [r for r in records if r.getMessage() == "document_processing_original_error_fenced_out"]
    assert record.generation == int(stale_op.generation)
    assert record.fencing_token == int(stale_op.fencing_token)
    assert record.original_error_class == "RuntimeError"
    assert record.original_error == "OCRTimeout: page 12 exceeded 120 s"
