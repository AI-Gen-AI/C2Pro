"""G4 real-PostgreSQL recovery contract for a TRUSTED document projection.

The test exercises the routing ledger and persisted ACK, but substitutes the
Celery publish operation. It does not claim that Railway Beat was observed.
"""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.analysis.adapters.persistence.document_artifact_repository import (
    SqlAlchemyDocumentArtifactRepository,
)
from src.analysis.domain.contracts import DocumentArtifact, RiskItem
from src.core.tasks import project_graph_tasks as tasks
from src.documents.domain.models import DocumentType
from src.temporal.adapters.persistence.project_snapshot_repository import (
    SqlAlchemyProjectSnapshotRepository,
)
from tests.integration.document_flow.test_budget_revision_authority_flow import _budget_xlsx, _trust
from tests.integration.document_flow.test_contract_revision_authority_flow import _contract_scenario
from tests.integration.document_flow.test_contract_schedule_completion_flow import (
    PRICE_CLAUSE,
    _upload_and_ingest,
    worker,  # noqa: F401
)


@pytest.mark.asyncio
async def test_trusted_pending_projection_reenqueues_then_only_real_loaded_artifact_is_acknowledged(
    db: AsyncSession, worker, test_user, monkeypatch
) -> None:
    project_id, contract, revision = await _contract_scenario(db, worker, test_user)
    await _trust(db, test_user, project_id, contract, revision)

    ledger = text(
        "SELECT artifact_id, projection_state, enqueue_attempts "
        "FROM system_recovery.trusted_projection_index "
        "WHERE tenant_id = :tenant AND project_id = :project "
        "AND document_id = :document"
    )
    params = {
        "tenant": test_user.tenant_id,
        "project": project_id,
        "document": contract.id,
    }
    rows = (await db.execute(ledger, params)).all()
    assert len(rows) == 1, "a real trusted artifact must create one durable obligation"
    artifact_id: UUID = rows[0].artifact_id
    assert rows[0].projection_state == "pending"

    old = (datetime.now(UTC) - timedelta(minutes=5)).replace(tzinfo=None)
    await db.execute(
        text(
            "UPDATE system_recovery.trusted_projection_index "
            "SET created_at = :old, last_checked_at = NULL "
            "WHERE artifact_id = :aid"
        ),
        {"old": old, "aid": artifact_id},
    )
    await db.commit()

    @asynccontextmanager
    async def session_for_reconciler():
        yield db

    publish = AsyncMock(return_value=True)
    monkeypatch.setattr(tasks, "init_db", AsyncMock())
    monkeypatch.setattr(tasks, "get_raw_session", session_for_reconciler)
    monkeypatch.setattr(tasks, "is_project_graph_enabled", AsyncMock(return_value=True))
    monkeypatch.setattr(tasks, "enqueue_project_graph", publish)

    counts = await tasks.reconcile_trusted_projections(grace_seconds=120, batch_size=10)
    assert counts == {
        "scanned": 1,
        "enqueued": 1,
        "flag_disabled": 0,
        "exhausted": 0,
        "debounced": 0,
    }
    publish.assert_awaited_once_with(project_id=project_id, tenant_id=test_user.tenant_id)
    pending = (await db.execute(ledger, params)).one()
    assert pending.projection_state == "pending"
    assert pending.enqueue_attempts == 1, "enqueue is NOT a projection ACK"

    repository = SqlAlchemyDocumentArtifactRepository(db)
    trusted = await repository.list_trusted_for_project(
        project_id=project_id, tenant_id=test_user.tenant_id
    )
    assert len(trusted) == 1
    assert trusted[0].document_id == str(contract.id)
    assert (
        await repository.mark_loaded_projected(project_id=project_id, tenant_id=test_user.tenant_id)
        == 1
    )
    await db.commit()
    assert (await db.execute(ledger, params)).one().projection_state == "projected"

    publish.reset_mock()
    again = await tasks.reconcile_trusted_projections(grace_seconds=120, batch_size=10)
    assert again["scanned"] == again["enqueued"] == 0
    publish.assert_not_awaited()


# -- JV1: verified-subset projection, terminal block and reconciler hardening ---

_LEDGER = text(
    "SELECT artifact_id, document_id, projection_state, enqueue_attempts, projection_detail, "
    "last_checked_at FROM system_recovery.trusted_projection_index "
    "WHERE tenant_id = :tenant AND project_id = :project ORDER BY created_at"
)


class _Governance:
    requeue_countdown_seconds = 1

    async def acquire_tenant_slot(self, _tenant) -> bool:
        return True

    async def release_tenant_slot(self, _tenant) -> None:
        return None

    async def clear_project_pending(self, _project) -> None:
        return None


def _patch_runtime(monkeypatch, db: AsyncSession) -> None:
    @asynccontextmanager
    async def session_for_run():
        yield db

    monkeypatch.setattr(tasks, "init_db", AsyncMock())
    monkeypatch.setattr(tasks, "get_raw_session", session_for_run)
    monkeypatch.setattr(tasks, "is_project_graph_enabled", AsyncMock(return_value=True))


def _risk(title: str, quote: str | None, status: str) -> RiskItem:
    return RiskItem(
        title=title,
        description=title,
        category="COST",
        source_quote=quote,
        source_quote_status=status,
        clause_ref="1",
    )


async def _trust_with_risks(
    db, test_user, project_id, contract, revision, risks, *, selective: bool = False
) -> None:
    artifact = DocumentArtifact(
        document_id=str(contract.id),
        document_revision_id=str(revision.revision_id),
        doc_type="contract",
        extracted_risks=risks,
        confidence_score=0.9,
        selective_review=(
            {"schema": "adr034/v1", "kind": "trusted_projection"} if selective else None
        ),
    )
    await SqlAlchemyDocumentArtifactRepository(db).save(
        artifact, project_id=project_id, tenant_id=test_user.tenant_id
    )
    await db.commit()


async def _run_graph(db, test_user, project_id) -> dict:
    result = await tasks._run_project_graph_async(
        project_id=project_id, tenant_id=test_user.tenant_id, governance=_Governance()
    )
    await db.commit()
    return result


async def _ledger(db, test_user, project_id):
    return (await db.execute(_LEDGER, {"tenant": test_user.tenant_id, "project": project_id})).all()


async def _risk_health(db, test_user, project_id) -> tuple[dict, dict]:
    snapshot = await SqlAlchemyProjectSnapshotRepository(db).latest(project_id, test_user.tenant_id)
    assert snapshot is not None
    vector = snapshot.health_vector
    return vector, next(d for d in vector["dimensions"] if d["dimension"] == "risk")


MIXED_RISKS = [
    ("verified", PRICE_CLAUSE, "VERIFIED"),
    ("not found", None, "NOT_FOUND_IN_DOCUMENT"),
    ("quote nowhere", "text present in no physical clause", "VERIFIED"),
]


@pytest.mark.parametrize("selective", [False, True], ids=["standard", "selective_auto_accept"])
async def test_partial_subset_acks_and_health_shows_coverage(
    db, worker, test_user, monkeypatch, selective
) -> None:
    project_id, contract, revision = await _contract_scenario(db, worker, test_user)
    await _trust_with_risks(
        db,
        test_user,
        project_id,
        contract,
        revision,
        [_risk(*r) for r in MIXED_RISKS],
        selective=selective,
    )
    _patch_runtime(monkeypatch, db)

    result = await _run_graph(db, test_user, project_id)

    assert result["status"] == "ok"
    assert result["projected_obligations"] == 1 and result["blocked_obligations"] == 0
    [row] = await _ledger(db, test_user, project_id)
    assert row.projection_state == "projected"
    vector, risk = await _risk_health(db, test_user, project_id)
    assert vector["risk_coverage"]["status"] == "partial"
    assert (vector["risk_coverage"]["included"], vector["risk_coverage"]["excluded"]) == (1, 2)
    assert risk["score"] is not None
    assert risk["missing_data"][0].startswith("partial risk coverage")
    assert "canonical state withheld" not in " ".join(risk["missing_data"])
    reasons = {e["reason"] for e in vector["risk_coverage"]["excluded_risks"]}
    assert reasons == {"unverified_quote", "no_anchor"}


async def test_all_unverified_projects_clauses_and_health_is_insufficient_not_fake(
    db, worker, test_user, monkeypatch
) -> None:
    project_id, contract, revision = await _contract_scenario(db, worker, test_user)
    await _trust_with_risks(
        db,
        test_user,
        project_id,
        contract,
        revision,
        [_risk("x", None, "NOT_FOUND_IN_DOCUMENT")],
    )
    _patch_runtime(monkeypatch, db)

    result = await _run_graph(db, test_user, project_id)

    assert result["status"] == "ok"
    assert result["canonical_state_materialization"]["clause_count"] >= 1
    assert result["canonical_state_materialization"]["risk_count"] == 0
    [row] = await _ledger(db, test_user, project_id)
    assert row.projection_state == "projected"
    vector, risk = await _risk_health(db, test_user, project_id)
    assert risk["score"] is None
    assert risk["missing_data"][0].startswith("insufficient risk coverage")
    assert vector["risk_coverage"]["status"] == "insufficient"
    assert vector["composite_score"] is None or risk["score"] is None


async def test_true_block_is_terminal_blocked_and_never_burns_retries(
    db, worker, test_user, monkeypatch
) -> None:
    project_id, contract, revision = await _contract_scenario(db, worker, test_user)
    await _trust_with_risks(
        db, test_user, project_id, contract, revision, [_risk("v", PRICE_CLAUSE, "VERIFIED")]
    )
    # No physical clause is bound to the trusted revision: a genuinely unusable source.
    await db.execute(
        text("UPDATE clauses SET revision_id = NULL WHERE document_id = :d"), {"d": contract.id}
    )
    await db.commit()
    _patch_runtime(monkeypatch, db)

    result = await _run_graph(db, test_user, project_id)

    assert result["status"] == "partial_canonical_state"
    assert result["blocked_obligations"] == 1 and result["projected_obligations"] == 0
    [row] = await _ledger(db, test_user, project_id)
    assert row.projection_state == "blocked"
    assert row.projection_detail["reason"] in {
        "no_revision_bound_clauses",
        "missing_clause_source_revision",
    }
    # The reconciler never scans a blocked row: no enqueue, no attempt.
    await db.execute(
        text("UPDATE system_recovery.trusted_projection_index SET created_at = :old"),
        {"old": (datetime.now(UTC) - timedelta(minutes=10)).replace(tzinfo=None)},
    )
    await db.commit()
    publish = AsyncMock(return_value=True)
    monkeypatch.setattr(tasks, "enqueue_project_graph", publish)
    counts = await tasks.reconcile_trusted_projections(grace_seconds=120, batch_size=10)
    assert counts["scanned"] == 0 and counts["enqueued"] == 0
    publish.assert_not_awaited()
    assert (await _ledger(db, test_user, project_id))[0].enqueue_attempts == 0


async def test_on_conflict_repend_resets_attempts_and_blocked_detail(db, worker, test_user) -> None:
    from src.analysis.adapters.persistence import document_artifact_repository as repo

    project_id, contract, revision = await _contract_scenario(db, worker, test_user)
    await _trust(db, test_user, project_id, contract, revision)
    [row] = await _ledger(db, test_user, project_id)
    await db.execute(
        text(
            "UPDATE system_recovery.trusted_projection_index SET enqueue_attempts = 12, "
            "projection_state = 'blocked', last_checked_at = now() AT TIME ZONE 'utc', "
            'projection_detail = \'{"reason": "x"}\'::jsonb WHERE artifact_id = :a'
        ),
        {"a": row.artifact_id},
    )
    await db.execute(
        repo._RECORD_OBLIGATION_SQL,
        {
            "artifact_id": str(row.artifact_id),
            "document_id": str(contract.id),
            "project_id": str(project_id),
            "tenant_id": str(test_user.tenant_id),
            "artifact_version": 1,
            "artifact_hash": "h" * 64,
            "materialization_state": "not_required",
        },
    )
    await db.commit()
    [after] = await _ledger(db, test_user, project_id)
    assert after.projection_state == "pending"
    assert after.enqueue_attempts == 0
    assert after.last_checked_at is None and after.projection_detail is None


async def test_debounced_enqueue_does_not_increment_attempts(
    db, worker, test_user, monkeypatch
) -> None:
    project_id, contract, revision = await _contract_scenario(db, worker, test_user)
    await _trust(db, test_user, project_id, contract, revision)
    await db.execute(
        text("UPDATE system_recovery.trusted_projection_index SET created_at = :old"),
        {"old": (datetime.now(UTC) - timedelta(minutes=10)).replace(tzinfo=None)},
    )
    await db.commit()
    _patch_runtime(monkeypatch, db)
    monkeypatch.setattr(tasks, "enqueue_project_graph", AsyncMock(return_value=False))

    counts = await tasks.reconcile_trusted_projections(grace_seconds=120, batch_size=10)

    assert counts["debounced"] == 1 and counts["enqueued"] == 0
    [row] = await _ledger(db, test_user, project_id)
    assert row.enqueue_attempts == 0 and row.projection_state == "pending"


async def test_old_exhausted_row_does_not_starve_a_new_obligation(
    db, worker, test_user, monkeypatch
) -> None:
    project_id, contract, revision = await _contract_scenario(db, worker, test_user)
    await _trust(db, test_user, project_id, contract, revision)
    budget, budget_revision = await _upload_and_ingest(
        db,
        worker,
        test_user,
        project_id,
        filename="budget.xlsx",
        content=_budget_xlsx(1_000_000),
        document_type=DocumentType.BUDGET,
    )
    await _trust(db, test_user, project_id, budget, budget_revision)
    rows = await _ledger(db, test_user, project_id)
    assert len(rows) == 2
    old = (datetime.now(UTC) - timedelta(minutes=10)).replace(tzinfo=None)
    await db.execute(
        text("UPDATE system_recovery.trusted_projection_index SET created_at = :old"), {"old": old}
    )
    await db.execute(
        text(
            "UPDATE system_recovery.trusted_projection_index SET enqueue_attempts = 12 "
            "WHERE artifact_id = :a"
        ),
        {"a": rows[0].artifact_id},
    )
    await db.commit()
    _patch_runtime(monkeypatch, db)
    publish = AsyncMock(return_value=True)
    monkeypatch.setattr(tasks, "enqueue_project_graph", publish)

    counts = await tasks.reconcile_trusted_projections(grace_seconds=120, batch_size=10)

    assert counts["enqueued"] == 1 and counts["exhausted"] == 0
    publish.assert_awaited_once()
    after = {r.artifact_id: r.enqueue_attempts for r in await _ledger(db, test_user, project_id)}
    assert after[rows[0].artifact_id] == 12, "an exhausted row is not incremented further"
    assert after[rows[1].artifact_id] == 1


async def test_reevaluate_exhausted_recovers_stuck_rows_once_and_is_idempotent(
    db, worker, test_user, monkeypatch
) -> None:
    project_id, contract, revision = await _contract_scenario(db, worker, test_user)
    await _trust_with_risks(
        db, test_user, project_id, contract, revision, [_risk(*r) for r in MIXED_RISKS]
    )
    # State of a pilot row stuck before the fix: pending, 12 attempts.
    await db.execute(
        text("UPDATE system_recovery.trusted_projection_index SET enqueue_attempts = 12"),
    )
    await db.commit()
    _patch_runtime(monkeypatch, db)
    publish = AsyncMock(return_value=True)
    monkeypatch.setattr(tasks, "enqueue_project_graph", publish)

    first = await tasks.reevaluate_exhausted_projections(tenant_id=test_user.tenant_id)
    assert first == {
        "reopened": 1,
        "skipped_unchanged": 0,
        "projects": 1,
        "enqueued": 1,
        "debounced": 0,
        "enqueue_failed": 0,
    }
    publish.assert_awaited_once_with(project_id=project_id, tenant_id=test_user.tenant_id)
    [row] = await _ledger(db, test_user, project_id)
    assert row.projection_state == "pending" and row.enqueue_attempts == 0
    evidence = row.projection_detail["reevaluation"]
    assert evidence["previous_attempts"] == 12 and evidence["previous_state"] == "pending"

    # Another tenant's call re-opens nothing; a repeat finds nothing exhausted.
    assert (await tasks.reevaluate_exhausted_projections(tenant_id=uuid4()))["reopened"] == 0
    assert (await tasks.reevaluate_exhausted_projections(tenant_id=test_user.tenant_id))[
        "reopened"
    ] == 0

    # The re-run under the new rules acks the previously stuck obligation.
    result = await _run_graph(db, test_user, project_id)
    assert result["projected_obligations"] == 1
    [done] = await _ledger(db, test_user, project_id)
    assert done.projection_state == "projected"


# -- G5 review fixes -----------------------------------------------------------

import json  # noqa: E402

from src.analysis.adapters.persistence.document_artifact_repository import (  # noqa: E402
    PROJECTION_DETAIL_ALLOWED_KEYS,
    REEVALUATION_ALLOWED_KEYS,
)

SECRET_TITLE = "SECRET-RISK-TITLE-4711"
SECRET_QUOTE = "SECRET quote that exists in no clause"


async def _block_by_unbinding_clauses(db, worker, test_user, monkeypatch):
    """Trusted artifact with risks whose titles must never reach system_recovery."""
    project_id, contract, revision = await _contract_scenario(db, worker, test_user)
    await _trust_with_risks(
        db,
        test_user,
        project_id,
        contract,
        revision,
        [_risk(SECRET_TITLE, SECRET_QUOTE, "VERIFIED"), _risk("v", PRICE_CLAUSE, "VERIFIED")],
    )
    await db.execute(
        text("UPDATE clauses SET revision_id = NULL WHERE document_id = :d"), {"d": contract.id}
    )
    await db.commit()
    _patch_runtime(monkeypatch, db)
    result = await _run_graph(db, test_user, project_id)
    assert result["status"] == "partial_canonical_state"
    return project_id, contract


async def test_blocked_projection_detail_is_operational_only_no_risk_text(
    db, worker, test_user, monkeypatch
) -> None:
    project_id, _ = await _block_by_unbinding_clauses(db, worker, test_user, monkeypatch)
    [row] = await _ledger(db, test_user, project_id)
    detail = row.projection_detail
    assert set(detail) <= PROJECTION_DETAIL_ALLOWED_KEYS
    assert detail["reason"] and detail["evidence_fp"] and detail["artifact_ids"]
    assert detail["excluded"] == 2 and detail["excluded_by_reason"] == {"no_anchor": 2}
    serialized = json.dumps(detail)
    for forbidden in (SECRET_TITLE, SECRET_QUOTE, "title", "quote", "PRICE", "euros"):
        assert forbidden not in serialized
    assert "excluded_risks" not in detail


async def test_coverage_is_persisted_with_the_state_and_heals_legacy_rows(
    db, worker, test_user, monkeypatch
) -> None:
    project_id, contract, revision = await _contract_scenario(db, worker, test_user)
    await _trust_with_risks(
        db, test_user, project_id, contract, revision, [_risk(*r) for r in MIXED_RISKS]
    )
    _patch_runtime(monkeypatch, db)
    await _run_graph(db, test_user, project_id)
    stored = (
        await db.execute(
            text("SELECT risk_coverage FROM project_states WHERE project_id = :p"),
            {"p": project_id},
        )
    ).scalar_one()
    assert stored["status"] == "partial" and stored["state_fingerprint"]

    # A legacy/unbound row (NULL) is healed by the next run over unchanged entities.
    await db.execute(
        text("UPDATE project_states SET risk_coverage = NULL WHERE project_id = :p"),
        {"p": project_id},
    )
    await db.commit()
    await _run_graph(db, test_user, project_id)
    healed = (
        await db.execute(
            text("SELECT risk_coverage FROM project_states WHERE project_id = :p"),
            {"p": project_id},
        )
    ).scalar_one()
    assert healed == stored
    vector, risk = await _risk_health(db, test_user, project_id)
    assert vector["risk_coverage"]["status"] == "partial" and risk["score"] is not None


async def test_scheduled_snapshot_reads_coverage_from_the_persisted_state(
    db, worker, test_user, monkeypatch
) -> None:
    from src.project_state.adapters.persistence.project_state_repository import (
        SqlAlchemyProjectStateRepository,
    )
    from src.temporal.application.snapshot_writer import SnapshotWriter
    from src.temporal.domain.project_snapshot import SnapshotTrigger

    project_id, contract, revision = await _contract_scenario(db, worker, test_user)
    await _trust_with_risks(
        db,
        test_user,
        project_id,
        contract,
        revision,
        [_risk("x", None, "NOT_FOUND_IN_DOCUMENT")],
    )
    _patch_runtime(monkeypatch, db)
    await _run_graph(db, test_user, project_id)
    # No graph snapshot is consulted: wipe them, then write a first-ever scheduled one.
    await db.execute(text("DELETE FROM project_snapshots WHERE project_id = :p"), {"p": project_id})
    await db.commit()
    snapshot = await SnapshotWriter(
        SqlAlchemyProjectStateRepository(db), SqlAlchemyProjectSnapshotRepository(db)
    ).write_snapshot(project_id, test_user.tenant_id, SnapshotTrigger.SCHEDULED)
    risk = next(d for d in snapshot.health_vector["dimensions"] if d["dimension"] == "risk")
    assert snapshot.health_vector["risk_coverage"]["status"] == "insufficient"
    assert risk["score"] is None  # never the clean 90


async def test_reevaluate_is_idempotent_for_an_unchanged_blocked_artifact(
    db, worker, test_user, monkeypatch
) -> None:
    project_id, _ = await _block_by_unbinding_clauses(db, worker, test_user, monkeypatch)
    publish = AsyncMock(return_value=True)
    monkeypatch.setattr(tasks, "enqueue_project_graph", publish)

    first = await tasks.reevaluate_exhausted_projections(tenant_id=test_user.tenant_id)
    assert first["reopened"] == 1
    [row] = await _ledger(db, test_user, project_id)
    assert set(row.projection_detail["reevaluation"]) <= REEVALUATION_ALLOWED_KEYS
    await _run_graph(db, test_user, project_id)  # same evidence: blocks again
    [row] = await _ledger(db, test_user, project_id)
    assert row.projection_state == "blocked"
    assert "reevaluation" in row.projection_detail, "re-evaluation record survives the re-block"

    publish.reset_mock()
    second = await tasks.reevaluate_exhausted_projections(tenant_id=test_user.tenant_id)
    assert second["reopened"] == 0 and second["skipped_unchanged"] == 1
    publish.assert_not_awaited()
    assert (await _ledger(db, test_user, project_id))[0].projection_state == "blocked"

    # Changed artifact (new hash) => re-open again.
    await db.execute(
        text("UPDATE system_recovery.trusted_projection_index SET artifact_hash = :h"),
        {"h": "f" * 64},
    )
    await db.commit()
    assert (await tasks.reevaluate_exhausted_projections(tenant_id=test_user.tenant_id))[
        "reopened"
    ] == 1
    # Explicit force re-opens an unchanged one.
    await db.execute(
        text("UPDATE system_recovery.trusted_projection_index SET projection_state='blocked'")
    )
    await db.commit()
    forced = await tasks.reevaluate_exhausted_projections(tenant_id=test_user.tenant_id, force=True)
    assert forced["reopened"] == 1


async def test_publish_lost_after_commit_leaves_rows_recoverable_by_the_reconciler(
    db, worker, test_user, monkeypatch
) -> None:
    project_id, _ = await _block_by_unbinding_clauses(db, worker, test_user, monkeypatch)
    broker_down = AsyncMock(side_effect=ConnectionError("broker down"))
    monkeypatch.setattr(tasks, "enqueue_project_graph", broker_down)

    counts = await tasks.reevaluate_exhausted_projections(tenant_id=test_user.tenant_id)

    assert counts["reopened"] == 1 and counts["enqueue_failed"] == 1 and counts["enqueued"] == 0
    await db.rollback()  # prove the re-open was committed, not just flushed
    [row] = await _ledger(db, test_user, project_id)
    assert (row.projection_state, row.enqueue_attempts, row.last_checked_at) == (
        "pending",
        0,
        None,
    )
    await db.execute(
        text("UPDATE system_recovery.trusted_projection_index SET created_at = :old"),
        {"old": (datetime.now(UTC) - timedelta(minutes=10)).replace(tzinfo=None)},
    )
    await db.commit()
    recovered = AsyncMock(return_value=True)
    monkeypatch.setattr(tasks, "enqueue_project_graph", recovered)
    reconciled = await tasks.reconcile_trusted_projections(grace_seconds=120, batch_size=10)
    assert reconciled["enqueued"] == 1
    recovered.assert_awaited_once_with(project_id=project_id, tenant_id=test_user.tenant_id)


def test_real_celery_and_redis_broker_receive_the_enqueue_publish() -> None:
    """Real broker for the publish half of the re-open -> publish sequence.

    The suite stubs ``celery`` in-process (tests/fixtures/sdk_isolators.py), so
    the REAL Celery app is exercised in a subprocess: the unmodified
    ``enqueue_project_graph`` -> ``run_project_graph.delay`` -> Redis. Simulated
    (stated, not hidden): the tenant flag lookup (always on) and the governance
    debounce (pass-through). Not simulated: Celery configuration/routing,
    serialization and the Redis broker. No worker consumes the message; the test
    pops and inspects it. The DB half (commit before publish, recoverability)
    is proven by the other tests in this module on real PostgreSQL.
    """
    import base64
    import subprocess
    import sys
    import textwrap
    from urllib.parse import urlsplit, urlunsplit

    import redis as redis_lib
    from kombu.utils.json import loads as kombu_loads

    # Isolation: never touch the shared analysis queue. The publish goes to a
    # dedicated Redis DB index AND a uniquely named queue (per-test uuid); only
    # that one key is read and deleted. No drain of any real queue name.
    base = urlsplit(os.environ.get("REDIS_URL", "redis://localhost:6379/0"))
    if base.scheme not in {"redis", "rediss"}:
        pytest.skip("REDIS_URL is not a redis:// URL; cannot isolate the broker test")
    isolated_db = "14"
    isolated_url = urlunsplit(base._replace(path=f"/{isolated_db}"))
    queue = f"test_isolated_projection_publish_{uuid4().hex}"
    client = redis_lib.Redis.from_url(isolated_url)
    try:
        client.ping()
    except redis_lib.RedisError:
        pytest.skip("no Redis broker reachable")
    project_id, tenant_id = uuid4(), uuid4()
    script = textwrap.dedent(
        f"""
        import asyncio
        from uuid import UUID
        from src.core.tasks import project_graph_tasks as t
        from src.core.tasks.celery_app import celery_app

        # Fail closed: refuse to publish unless the broker is the isolated DB.
        assert str(celery_app.conf.broker_url).rstrip("/").endswith("/{isolated_db}"), (
            "broker not pinned to the isolated Redis DB"
        )
        celery_app.conf.task_routes = {{
            "project_graph.run": {{"queue": "{queue}"}},
        }}

        async def _on(_tenant):
            return True

        class _Pass:
            async def should_enqueue_project(self, _p):
                return True

        t.is_project_graph_enabled = _on
        queued = asyncio.run(t.enqueue_project_graph(
            project_id=UUID("{project_id}"), tenant_id=UUID("{tenant_id}"),
            governance=_Pass()))
        assert queued is True
        """
    )
    try:
        result = subprocess.run(  # noqa: S603
            [sys.executable, "-c", script],
            cwd=str(__import__("pathlib").Path(__file__).resolve().parents[2]),
            env={
                **os.environ,
                "PYTHONPATH": ".",
                "CELERY_BROKER_URL": isolated_url,
                "CELERY_RESULT_BACKEND": isolated_url,
            },
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        assert result.returncode == 0, result.stderr[-2000:]
        raw = client.lpop(queue)
        assert raw is not None, "message must be on the isolated Redis queue"
        envelope = kombu_loads(raw)
        assert envelope["headers"]["task"] == "project_graph.run"
        body = kombu_loads(base64.b64decode(envelope["body"]))
        assert body[1]["project_id"] == str(project_id)
        assert body[1]["tenant_id"] == str(tenant_id)
    finally:
        client.delete(queue)  # only the unique key created by this test
        client.close()
