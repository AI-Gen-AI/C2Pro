"""Actual PostgreSQL temporal history and tenant isolation (disposable local database)."""

from __future__ import annotations

import os
from datetime import date, datetime, time, timedelta
from hashlib import sha256
from importlib import util
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlparse
from uuid import uuid4, uuid5

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from openpyxl import Workbook
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from src.alerts.adapters.http import deadline_router
from src.alerts.adapters.http.deadline_router import _response
from src.alerts.adapters.persistence.alert_repository import SqlAlchemyAlertRepository
from src.alerts.adapters.persistence.contract_deadlines import (
    change_status,
    get_deadline,
    list_deadlines,
    persist_revision_deadlines,
    reevaluate_project,
)
from src.alerts.domain.contract_deadline import (
    DeadlineStatus,
    DeadlineStatusRequired,
    deadline_identity,
)
from src.analysis.adapters.persistence.document_artifact_repository import (
    SqlAlchemyDocumentArtifactRepository,
)
from src.analysis.adapters.persistence.models import Alert, DocumentArtifactORM
from src.analysis.domain.trust import CandidateBinding, TrustedCommitOutcome, artifact_digest
from src.core.tenants.types import require_tenant_id

# Register referenced SQLAlchemy models.
from src.documents.adapters.parsers.excel_file_parser import ExcelFileParser
from src.documents.adapters.persistence.models import ClauseORM  # noqa: F401
from src.documents.application.structured_source_units import stage_structured_source_units
from src.projects.adapters.persistence.models import ProjectORM  # noqa: F401

DSN = os.getenv("C2PRO_DEADLINES_TEST_DSN")
pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(not DSN, reason="disposable PostgreSQL required (C2PRO_DEADLINES_TEST_DSN)"),
]


def _migration(name):
    file = Path(__file__).resolve().parents[3] / "alembic/versions" / (name + ".py")
    spec = util.spec_from_file_location(name, file)
    assert spec is not None
    assert spec.loader is not None
    module = util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    "quote",
    [
        "Deadline for delivery is 2027-06-30.",
        "The Contractor shall achieve Completion by 30 June 2027",
        "The contractual completion date is June 30, 2027.",
        "Fecha de finalización: 30/06/2027",
    ],
    ids=["iso", "english-obligation", "english-declaration", "spanish-declaration"],
)
async def test_temporal_history_override_and_rls(
    tmp_path: Path, quote: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert DSN
    parsed = urlparse(DSN)
    assert parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    assert parsed.path.endswith("_deadlines_test"), "requires a dedicated, empty deadlines database"
    engine = create_async_engine(DSN.replace("postgresql://", "postgresql+asyncpg://", 1))
    role = "deadline_" + uuid4().hex[:12] + "_role"
    tenant, foreign, project, document, revision, clause, deadline = [uuid4() for _ in range(7)]
    due = date(2027, 6, 30)
    timeline_migration = _migration("20261220_0002_contract_deadlines")
    proposal_migration = _migration("20261220_0003_deadline_schedule_match")
    source_units_migration = _migration("20261104_0001_document_source_units")
    try:
        async with engine.connect() as conn:
            transaction = await conn.begin()
            try:
                for sql in [
                    "SET LOCAL search_path TO public",
                    f"CREATE ROLE {role} NOSUPERUSER NOBYPASSRLS",
                    "CREATE TABLE projects (id uuid PRIMARY KEY, tenant_id uuid NOT NULL)",
                    """CREATE TABLE documents (
                        id uuid PRIMARY KEY, project_id uuid, tenant_id uuid, document_type text)""",
                    "CREATE TABLE analyses (id uuid PRIMARY KEY)",
                    "CREATE TABLE users (id uuid PRIMARY KEY)",
                    """CREATE TABLE clauses (
                        id uuid PRIMARY KEY, tenant_id uuid, project_id uuid, document_id uuid,
                        revision_id uuid, title text, full_text text,
                        text_start_offset integer, text_end_offset integer,
                        clause_code text DEFAULT 'AUTO-001')""",
                    """CREATE TABLE document_revisions (
                        revision_id uuid PRIMARY KEY, document_id uuid, project_id uuid, tenant_id uuid,
                        valid_to timestamp, blob_hash text, rev_no integer NOT NULL DEFAULT 1,
                        UNIQUE(revision_id, document_id, project_id, tenant_id))""",
                ]:
                    await conn.execute(text(sql))
                await conn.run_sync(lambda sync: Alert.__table__.create(sync))
                await conn.run_sync(_create_trust_projection_fixture)
                for sql in (
                    *timeline_migration.UPGRADE_STATEMENTS,
                    *proposal_migration.UPGRADE_STATEMENTS,
                ):
                    await conn.execute(text(sql))
                await conn.execute(text(source_units_migration.CREATE_SOURCE_UNITS))
                await conn.execute(
                    text("INSERT INTO projects VALUES (:id,:tenant)"),
                    {"id": project, "tenant": tenant},
                )
                ids = {
                    "revision": revision,
                    "document": document,
                    "project": project,
                    "tenant": tenant,
                    "clause": clause,
                    "deadline": deadline,
                    "due": due,
                }
                await conn.execute(
                    text(
                        "INSERT INTO document_revisions VALUES (:revision,:document,:project,:tenant,NULL,NULL)"
                    ),
                    ids,
                )
                await conn.execute(text(f"GRANT USAGE ON SCHEMA public TO {role}"))
                await conn.execute(text(f"GRANT USAGE ON SCHEMA system_recovery TO {role}"))
                await conn.execute(
                    text(
                        f"GRANT SELECT, INSERT, UPDATE ON system_recovery.trusted_projection_index TO {role}"
                    )
                )
                await conn.execute(
                    text(
                        f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {role}"
                    )
                )
                await conn.execute(
                    text(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {role}")
                )
                await conn.execute(text(f"SET LOCAL ROLE {role}"))
                await conn.execute(
                    text("SELECT set_config('app.current_tenant', :tenant, true)"),
                    {"tenant": str(tenant)},
                )
                await conn.execute(
                    text("""
                    INSERT INTO clauses VALUES (:clause,:tenant,:project,:document,:revision,
                        'Delivery',:quote,0,:end,'3.2')
                """),
                    {**ids, "quote": quote, "end": len(quote)},
                )
                parsed_text = quote
                for unrelated_quote in (
                    "The warranty shall expire by June 30, 2027.",
                    "Plazo de entrega de la oferta: 30 de junio de 2027.",
                ):
                    start = len(parsed_text) + 1
                    parsed_text += "\n" + unrelated_quote
                    await conn.execute(
                        text("""
                        INSERT INTO clauses VALUES (:clause,:tenant,:project,:document,:revision,
                            'Other terms',:quote,:start,:end)
                        """),
                        {
                            **ids,
                            "clause": uuid4(),
                            "quote": unrelated_quote,
                            "start": start,
                            "end": len(parsed_text),
                        },
                    )
                deadline = deadline_identity(revision, clause, 0)
                metadata = {
                    "parsed_text": parsed_text,
                    "parsed_text_revision_id": str(revision),
                    "parsed_text_page_spans_by_revision": {
                        str(revision): {
                            "revision_id": str(revision),
                            "blob_hash": "f" * 64,
                            "origin": "pdf_file_parser",
                            "status": "OBSERVED_ONLY",
                            "parsed_text_sha256": sha256(parsed_text.encode()).hexdigest(),
                            "source_pages": 1,
                            "pages": [{"page": 1, "status": "NATIVE_TEXT"}],
                            "spans": [
                                {
                                    "page": 1,
                                    "start_offset": 0,
                                    "end_offset": len(parsed_text),
                                    "method": "NATIVE",
                                    "page_verified": True,
                                }
                            ],
                        }
                    },
                }
                source = SimpleNamespace(document_metadata=metadata)
                source_revision = SimpleNamespace(revision_id=revision, blob_hash="f" * 64)
                async with AsyncSession(
                    bind=conn, expire_on_commit=False, join_transaction_mode="rollback_only"
                ) as session:
                    for _ in range(2):
                        assert (
                            await persist_revision_deadlines(
                                session,
                                document=source,
                                revision=source_revision,
                                parsed_text=parsed_text,
                                tenant_id=tenant,
                                project_id=project,
                                document_id=document,
                                as_of=due - timedelta(days=60),
                            )
                            == 1
                        )
                    extracted = await get_deadline(
                        session, tenant, project, deadline, include_verified_clause=True
                    )
                    assert extracted["quote"] == quote
                    assert _response(extracted, today=due).evidence.clause == "3.2"
                    await session.execute(
                        text("UPDATE clauses SET clause_code = 'AUTO-001' WHERE id=:clause"),
                        ids,
                    )
                    (unnumbered,) = await list_deadlines(
                        session, tenant, project, include_verified_clause=True
                    )
                    assert _response(unnumbered, today=due).evidence.clause is None
                    assert unnumbered["quote"] == quote
                    assert extracted["page"] == 1
                    assert extracted["due_date"] == due
                    assert (
                        await session.scalar(text("SELECT count(*) FROM contract_deadlines")) == 1
                    )
                    schedule_scenario = await session.begin_nested()
                    try:
                        await _exercise_schedule_projection(session, tmp_path, ids, deadline)
                    finally:
                        await schedule_scenario.rollback()
                    await _exercise_pilot_escalation(session, ids, deadline, monkeypatch)
                    assert await session.scalar(text("SELECT count(*) FROM alerts")) == 1
                    with pytest.raises(DeadlineStatusRequired):
                        await SqlAlchemyAlertRepository(session).delete(deadline, tenant)
                    row = await get_deadline(session, tenant, project, deadline, lock=True)
                    actor = uuid4()
                    await change_status(
                        session,
                        row,
                        DeadlineStatus.COMPLETED,
                        "Acta firmada",
                        actor,
                        due + timedelta(days=2),
                    )
                    await reevaluate_project(session, tenant, project, due + timedelta(days=30))
                    row = await get_deadline(session, tenant, project, deadline)
                    assert row["user_status"] == "completed"
                    assert row["severity"] == "critical"
                    assert (
                        await session.scalar(text("SELECT status::text FROM alerts")) == "resolved"
                    )
                    assert (
                        await session.scalar(
                            text(
                                "SELECT actor_id FROM contract_deadline_history WHERE event_type='status'"
                            )
                        )
                        == actor
                    )
                    await _exercise_trusted_revision_transition(session, ids, deadline)
                    await session.execute(
                        text("SELECT set_config('app.current_tenant', :tenant, true)"),
                        {"tenant": str(foreign)},
                    )
                    assert (
                        await session.scalar(text("SELECT count(*) FROM contract_deadlines")) == 0
                    )
                    assert (
                        await session.scalar(text("SELECT count(*) FROM contract_deadline_history"))
                        == 0
                    )
                    await session.execute(text("SELECT set_config('app.current_tenant', '', true)"))
                    assert (
                        await session.scalar(text("SELECT count(*) FROM contract_deadlines")) == 0
                    )
            finally:
                await transaction.rollback()
    finally:
        await engine.dispose()


async def _exercise_pilot_escalation(session, ids, deadline, monkeypatch):
    """T6: advance one persisted project and read the same deadline through the API handler."""
    tenant, project, due = (ids[key] for key in ("tenant", "project", "due"))
    today = due - timedelta(days=31)
    # Hold the API's wall clock at day zero. Later readings must come from the
    # persisted as_of, not from advancing a fake browser clock or passing it to the read.
    with monkeypatch.context() as patch:
        patch.setattr(deadline_router, "current_date", lambda: today)
        for step, remaining, severity, display_status in [
            (0, 31, "low", "unvalidated"),
            (20, 11, "medium", "unvalidated"),
            (27, 4, "high", "unvalidated"),
            (31, 0, "critical", "unvalidated"),  # days_remaining=0 drives "Vence hoy".
            (32, -1, "critical", "vencido_sin_confirmar"),
            (33, -2, "critical", "vencido_sin_confirmar"),
            (33, -2, "critical", "vencido_sin_confirmar"),  # Same day replay.
        ]:
            as_of = today + timedelta(days=step)
            assert await reevaluate_project(session, tenant, project, as_of) == 1
            row = await get_deadline(session, tenant, project, deadline)
            assert row is not None
            assert row["evaluated_as_of"] == as_of
            assert row["severity"] == severity
            response = await deadline_router.get_project_deadlines(
                project_id=project, tenant_id=tenant, _project=None, session=session
            )
            assert len(response.items) == 1
            item = response.items[0]
            assert (item.id, item.alert_id, item.due_date) == (deadline, deadline, due)
            assert item.status == "unconfirmed"
            assert (item.as_of, item.days_remaining) == (as_of, remaining)
            assert (item.severity, item.display_status) == (severity, display_status)
            result = await session.execute(
                text("""
                SELECT severity::text, status::text, alert_metadata->>'as_of',
                       alert_metadata->>'display_status'
                FROM alerts WHERE id=:id
                """),
                {"id": deadline},
            )
            assert result.one() == (severity, "open", as_of.isoformat(), display_status)

    result = await session.execute(
        text("""
        SELECT previous_value, new_value, as_of FROM contract_deadline_history
        WHERE deadline_id=:id AND event_type='severity' ORDER BY id
        """),
        {"id": deadline},
    )
    assert result.all() == [
        (None, "low", due - timedelta(days=60)),  # Initial extraction.
        ("low", "medium", today + timedelta(days=20)),
        ("medium", "high", today + timedelta(days=27)),
        ("high", "critical", due),  # Overdue and replay do not add a severity event.
    ]


def _create_trust_projection_fixture(sync):
    DocumentArtifactORM.__table__.create(sync)
    ops = Operations(MigrationContext.configure(sync))
    ops.execute("CREATE SCHEMA IF NOT EXISTS system_recovery")
    trust = _migration("20260927_0714_document_artifact_trust_state")
    trust.op = ops
    trust._create_projection_index()
    materialization = _migration("20261004_0002_trusted_artifact_materialization")
    ops.execute(materialization.ADD_MATERIALIZATION_COLUMNS_SQL)
    blocked = _migration("20261219_0001_projection_blocked_state")
    for sql in blocked.UPGRADE_STATEMENTS:
        ops.execute(sql)


async def _exercise_trusted_revision_transition(session, ids, old_deadline):
    tenant, project, doc, old_rev = (
        ids[key] for key in ("tenant", "project", "document", "revision")
    )
    new_rev, new_clause = uuid4(), uuid4()
    new_deadline = deadline_identity(new_rev, new_clause, 0)
    new_due = date(2027, 8, 1)
    active_clock = date(2027, 7, 15)
    repo = SqlAlchemyDocumentArtifactRepository(session)
    scope = require_tenant_id(str(tenant))

    def artifact(revision, ordinal, trust_state):
        payload = {
            "doc_type": "contract",
            "document_id": str(doc),
            "document_revision_id": str(revision),
        }
        return DocumentArtifactORM(
            artifact_id=uuid4(),
            document_id=doc,
            document_revision_id=revision,
            project_id=project,
            tenant_id=tenant,
            payload=payload,
            lifecycle_status="active",
            trust_state=trust_state,
            artifact_version=ordinal,
            artifact_hash=artifact_digest(payload),
        )

    async def visible_deadlines():
        return [row["id"] for row in await list_deadlines(session, tenant, project)]

    async def visible_alerts():
        return [
            row.id
            for row in await SqlAlchemyAlertRepository(session).list_for_project(project, tenant)
        ]

    session.add(artifact(old_rev, 1, "trusted"))
    await session.flush()
    assert await visible_deadlines() == [old_deadline]
    await session.execute(
        text("UPDATE document_revisions SET valid_to=now() WHERE revision_id=:revision"), ids
    )
    await session.execute(
        text("INSERT INTO document_revisions VALUES (:id,:document,:project,:tenant,NULL,NULL,2)"),
        {**ids, "id": new_rev},
    )
    assert await visible_deadlines() == [old_deadline]  # New upload alone cannot dislodge A.
    assert await visible_alerts() == [old_deadline]
    old_row = await get_deadline(session, tenant, project, old_deadline, lock=True)
    await change_status(session, old_row, DeadlineStatus.ON_TRACK, None, uuid4(), active_clock)
    # Reconcile a falsely retired A from deployment of the earlier latest-upload rule.
    await session.execute(
        text("UPDATE contract_deadlines SET retired=true WHERE id=:id"), {"id": old_deadline}
    )
    await reevaluate_project(session, tenant, project, active_clock)
    restored = await get_deadline(session, tenant, project, old_deadline)
    assert restored["user_status"] == "on_track"
    assert (
        await session.scalar(
            text(
                "SELECT new_value FROM contract_deadline_history WHERE reason='trusted_revision_restored' AND event_type='retired'"
            )
        )
        == "active"
    )

    proposal = artifact(new_rev, 2, "proposed")
    session.add(proposal)
    await session.flush()
    quoted = "Deadline for delivery is 2027-08-01."
    await session.execute(
        text("INSERT INTO clauses VALUES (:id,:tenant,:project,:document,:rev,'C',:quote,0,:end)"),
        {**ids, "id": new_clause, "rev": new_rev, "quote": quoted, "end": len(quoted)},
    )
    # Use the actual ingestion projection to stage the source-bound C candidate.
    digest = "a" * 64
    metadata = {
        "parsed_text": quoted,
        "parsed_text_revision_id": str(new_rev),
        "parsed_text_page_spans_by_revision": {
            str(new_rev): {
                "revision_id": str(new_rev),
                "blob_hash": digest,
                "origin": "pdf_file_parser",
                "status": "OBSERVED_ONLY",
                "parsed_text_sha256": sha256(quoted.encode()).hexdigest(),
                "source_pages": 1,
                "pages": [{"page": 1, "status": "NATIVE_TEXT"}],
                "spans": [
                    {
                        "page": 1,
                        "start_offset": 0,
                        "end_offset": len(quoted),
                        "method": "NATIVE",
                        "page_verified": True,
                    }
                ],
            }
        },
    }
    assert (
        await persist_revision_deadlines(
            session,
            document=SimpleNamespace(document_metadata=metadata),
            revision=SimpleNamespace(revision_id=new_rev, blob_hash=digest),
            parsed_text=quoted,
            tenant_id=tenant,
            project_id=project,
            document_id=doc,
            as_of=active_clock,
        )
        == 1
    )
    assert await visible_deadlines() == [old_deadline]
    assert await visible_alerts() == [old_deadline]
    assert await get_deadline(session, tenant, project, new_deadline, lock=True) is None
    assert await session.scalar(text("SELECT count(*) FROM alerts")) == 1
    assert await session.scalar(text("SELECT count(*) FROM contract_deadlines")) == 2

    binding = CandidateBinding(proposal.artifact_id, doc, 2, proposal.artifact_hash)
    committed = await repo.commit_candidate(binding, tenant_id=scope)
    assert committed.outcome is TrustedCommitOutcome.COMMITTED
    assert await visible_deadlines() == [new_deadline]
    assert await visible_alerts() == [new_deadline]
    assert await get_deadline(session, tenant, project, old_deadline, lock=True) is None
    new_row = await get_deadline(session, tenant, project, new_deadline, lock=True)
    assert new_row["due_date"] == new_due
    assert new_row["user_status"] == "unconfirmed"
    assert (
        await session.scalar(
            text("SELECT retired FROM contract_deadlines WHERE id=:id"), {"id": old_deadline}
        )
        is True
    )
    assert (
        await session.scalar(
            text("SELECT status::text FROM alerts WHERE id=:id"), {"id": old_deadline}
        )
        == "resolved"
    )
    assert (
        await session.scalar(
            text("SELECT status::text FROM alerts WHERE id=:id"), {"id": new_deadline}
        )
        == "open"
    )
    replay = await repo.commit_candidate(binding, tenant_id=scope)
    assert replay.outcome is TrustedCommitOutcome.ALREADY_TRUSTED
    assert (
        await session.scalar(
            text(
                "SELECT count(*) FROM contract_deadline_history WHERE event_type='retired' AND reason='revision_superseded'"
            )
        )
        == 1
    )


async def _exercise_schedule_projection(session, tmp_path, ids, deadline):
    due = ids["due"]
    before = due - timedelta(days=10)
    tomorrow = due + timedelta(days=1)
    tenant, project = ids["tenant"], ids["project"]
    same_tenant_other_project, foreign_tenant = uuid4(), uuid4()
    schedule_document = uuid4()

    async def stage(tasks, *, document, row_tenant=tenant, row_project=project, revision=None):
        if revision is None:
            await session.execute(
                text("INSERT INTO documents VALUES (:document,:project,:tenant,'schedule')"),
                {"document": document, "project": row_project, "tenant": row_tenant},
            )
        else:
            await session.execute(
                text("UPDATE document_revisions SET valid_to=now() WHERE revision_id=:id"),
                {"id": revision},
            )
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Plan"
        sheet.append(["Task", "Start date", "End date"])
        for task, offset in tasks:
            end = datetime.combine(due + timedelta(days=offset), time.min)
            sheet.append([task, end - timedelta(days=5), end])
        new_revision = uuid4()
        filename = tmp_path / f"{new_revision}.xlsx"
        workbook.save(filename)
        workbook.close()
        digest = sha256(filename.read_bytes()).hexdigest()
        await session.execute(
            text("INSERT INTO document_revisions VALUES (:id,:doc,:project,:tenant,NULL,:digest)"),
            {
                "id": new_revision,
                "doc": document,
                "tenant": row_tenant,
                "project": row_project,
                "digest": digest,
            },
        )
        summary = await stage_structured_source_units(
            session=session,
            parser=ExcelFileParser(),
            file_path=filename,
            family="schedule",
            tenant_id=row_tenant,
            project_id=row_project,
            document_id=document,
            revision_id=new_revision,
            blob_hash=digest,
        )
        assert summary["units"] == len(tasks)
        return new_revision

    async def response(as_of=before):
        row = await get_deadline(session, tenant, project, deadline)
        return _response(row, as_of)

    async def override(status):
        row = await get_deadline(session, tenant, project, deadline, lock=True)
        await change_status(session, row, status, "Manual status", uuid4(), before)

    await override(DeadlineStatus.UNCONFIRMED)
    # A nearer namesake in each unrelated scope must not become a match.
    await stage([("Delivery", 0)], document=uuid4(), row_project=same_tenant_other_project)
    await stage([("Delivery", 0)], document=uuid4(), row_tenant=foreign_tenant)
    await reevaluate_project(session, tenant, project, before)
    assert (await response()).display_status == "unvalidated"

    first = await stage([("Delivery", -3), ("Testing", 0)], document=schedule_document)
    await reevaluate_project(session, tenant, project, before, reason="schedule_ingestion")
    on_time = await response()
    assert on_time.display_status == "validated_by_c2pro"
    assert on_time.schedule_match.activity_id == uuid5(first, "schedule_activity/Plan!2")
    assert on_time.schedule_match.planned_date == due - timedelta(days=3)
    assert 0.9 < on_time.schedule_match.confidence <= 1
    assert (
        await session.scalar(text("SELECT alert_metadata->>'display_status' FROM alerts"))
        == "validated_by_c2pro"
    )

    second = await stage([("Delivery", 10)], document=schedule_document, revision=first)
    await reevaluate_project(session, tenant, project, before, reason="schedule_ingestion")
    late = await response()
    assert late.display_status == "at_risk_by_schedule"
    assert late.schedule_match.activity_id != on_time.schedule_match.activity_id
    await override(DeadlineStatus.ON_TRACK)
    assert (await response()).display_status == "on_track"
    assert (await response()).proposal == "at_risk_by_schedule"
    due_today = await response(due)
    assert due_today.days_remaining == 0
    assert due_today.display_status == "on_track"
    assert due_today.severity == "critical"
    assert due_today.schedule_match is not None
    assert (await response(tomorrow)).display_status == "vencido_sin_confirmar"  # no daily run yet
    assert (await response(tomorrow)).schedule_match is None
    assert (await response(tomorrow)).forecast_status == "on_track"
    await override(DeadlineStatus.AT_RISK)
    assert (await response(tomorrow)).forecast_status == "at_risk"
    assert (await response(tomorrow)).display_status == "vencido_sin_confirmar"
    assert (await response(tomorrow)).severity == "critical"
    assert await session.scalar(text("SELECT status::text FROM alerts")) == "open"
    await override(DeadlineStatus.COMPLETED)
    assert (await response(tomorrow)).display_status == "completed"
    assert (await response(tomorrow)).severity == "critical"
    assert (await response(tomorrow)).forecast_status is None
    assert await session.scalar(text("SELECT status::text FROM alerts")) == "resolved"
    await override(DeadlineStatus.UNCONFIRMED)
    assert (await response()).display_status == "at_risk_by_schedule"
    await stage([("Delivery", 0), ("Delivery", 3)], document=schedule_document, revision=second)
    await reevaluate_project(session, tenant, project, before)
    ambiguous = await response()
    assert ambiguous.display_status == "unvalidated"
    assert ambiguous.schedule_match is None
    await reevaluate_project(session, tenant, project, due)
    assert (await response(due)).display_status == "unvalidated"
    assert (
        await session.scalar(text("SELECT alert_metadata->>'display_status' FROM alerts"))
        == "unvalidated"
    )
    await reevaluate_project(session, tenant, project, tomorrow)
    overdue = await response(tomorrow)
    assert overdue.display_status == "vencido_sin_confirmar"
    assert overdue.severity == "critical"
    await override(DeadlineStatus.ON_TRACK)
    patched = await response()
    assert patched.as_of == tomorrow
    assert patched.forecast_status == "on_track"
    assert patched.severity == "critical"
    assert patched.display_status == "vencido_sin_confirmar"
    assert (
        await session.scalar(text("SELECT alert_metadata->>'display_status' FROM alerts"))
        == "vencido_sin_confirmar"
    )
