"""Actual PostgreSQL temporal history and tenant isolation (disposable local database)."""

from __future__ import annotations

import os
from datetime import date, timedelta
from hashlib import sha256
from importlib import util
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlparse
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from src.alerts.adapters.persistence.contract_deadlines import (
    change_status,
    get_deadline,
    persist_revision_deadlines,
    reevaluate_project,
)
from src.alerts.domain.contract_deadline import DeadlineStatus, deadline_identity
from src.analysis.adapters.persistence.models import Alert

# Register referenced SQLAlchemy models.
from src.documents.adapters.persistence.models import ClauseORM  # noqa: F401
from src.projects.adapters.persistence.models import ProjectORM  # noqa: F401

DSN = os.getenv("C2PRO_DEADLINES_TEST_DSN")
pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(not DSN, reason="disposable PostgreSQL required"),
]


async def test_temporal_history_override_and_rls() -> None:
    assert DSN
    parsed = urlparse(DSN)
    assert parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    assert parsed.path.endswith("_test")
    engine = create_async_engine(DSN.replace("postgresql://", "postgresql+asyncpg://", 1))
    scope = "deadline_" + uuid4().hex[:12]
    role = scope + "_role"
    tenant, foreign, project, document, revision, clause, deadline = [uuid4() for _ in range(7)]
    due = date(2027, 6, 1)
    migration = (
        Path(__file__).resolve().parents[3] / "alembic/versions/20261220_0002_contract_deadlines.py"
    )
    spec = util.spec_from_file_location("deadline_migration", migration)
    assert spec and spec.loader
    module = util.module_from_spec(spec)
    spec.loader.exec_module(module)
    try:
        async with engine.connect() as conn:
            transaction = await conn.begin()
            try:
                for sql in [
                    f"CREATE SCHEMA {scope}",
                    f"SET LOCAL search_path TO {scope}",
                    f"CREATE ROLE {role} NOSUPERUSER NOBYPASSRLS",
                    "CREATE TABLE projects (id uuid PRIMARY KEY)",
                    "CREATE TABLE analyses (id uuid PRIMARY KEY)",
                    "CREATE TABLE users (id uuid PRIMARY KEY)",
                    """CREATE TABLE clauses (
                        id uuid PRIMARY KEY, tenant_id uuid, project_id uuid, document_id uuid,
                        revision_id uuid, title text, full_text text,
                        text_start_offset integer, text_end_offset integer)""",
                    """CREATE TABLE document_revisions (
                        revision_id uuid PRIMARY KEY, document_id uuid, project_id uuid, tenant_id uuid,
                        valid_to timestamp, UNIQUE(revision_id, document_id, project_id, tenant_id))""",
                ]:
                    await conn.execute(text(sql))
                await conn.run_sync(lambda sync: Alert.__table__.create(sync))
                for sql in module.UPGRADE_STATEMENTS:
                    await conn.execute(text(sql))
                await conn.execute(text("INSERT INTO projects VALUES (:id)"), {"id": project})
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
                        "INSERT INTO document_revisions VALUES (:revision,:document,:project,:tenant,NULL)"
                    ),
                    ids,
                )
                await conn.execute(text(f"GRANT USAGE ON SCHEMA {scope} TO {role}"))
                await conn.execute(
                    text(
                        f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA {scope} TO {role}"
                    )
                )
                await conn.execute(
                    text(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA {scope} TO {role}")
                )
                await conn.execute(text(f"SET LOCAL ROLE {role}"))
                await conn.execute(
                    text("SELECT set_config('app.current_tenant', :tenant, true)"),
                    {"tenant": str(tenant)},
                )
                quote = "Deadline for delivery is 2027-06-01."
                await conn.execute(
                    text("""
                    INSERT INTO clauses VALUES (:clause,:tenant,:project,:document,:revision,
                        'Delivery',:quote,0,:end)
                """),
                    {**ids, "quote": quote, "end": len(quote)},
                )
                deadline = deadline_identity(revision, clause, 0)
                metadata = {
                    "parsed_text": quote,
                    "parsed_text_revision_id": str(revision),
                    "parsed_text_page_spans_by_revision": {
                        str(revision): {
                            "revision_id": str(revision),
                            "blob_hash": "f" * 64,
                            "origin": "pdf_file_parser",
                            "status": "OBSERVED_ONLY",
                            "parsed_text_sha256": sha256(quote.encode()).hexdigest(),
                            "source_pages": 1,
                            "pages": [{"page": 1, "status": "NATIVE_TEXT"}],
                            "spans": [
                                {
                                    "page": 1,
                                    "start_offset": 0,
                                    "end_offset": len(quote),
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
                                parsed_text=quote,
                                tenant_id=tenant,
                                project_id=project,
                                document_id=document,
                                as_of=due - timedelta(days=60),
                            )
                            == 1
                        )
                    extracted = await get_deadline(session, tenant, project, deadline)
                    assert extracted["quote"] == quote and extracted["page"] == 1
                    assert (
                        await session.scalar(text("SELECT count(*) FROM contract_deadlines")) == 1
                    )
                    for offset, expected in [
                        (-60, "low"),
                        (-14, "medium"),
                        (-3, "high"),
                        (1, "critical"),
                        (1, "critical"),
                    ]:
                        assert (
                            await reevaluate_project(
                                session, tenant, project, due + timedelta(days=offset)
                            )
                            == 1
                        )
                        row = await get_deadline(session, tenant, project, deadline)
                        assert row["severity"] == expected
                    result = await session.execute(
                        text("""
                        SELECT previous_value, new_value, as_of FROM contract_deadline_history
                        WHERE deadline_id=:id AND event_type='severity' ORDER BY id
                    """),
                        {"id": deadline},
                    )
                    assert result.all() == [
                        (None, "low", due - timedelta(days=60)),
                        ("low", "medium", due - timedelta(days=14)),
                        ("medium", "high", due - timedelta(days=3)),
                        ("high", "critical", due + timedelta(days=1)),
                    ]
                    assert await session.scalar(text("SELECT count(*) FROM alerts")) == 1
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
                    assert row["user_status"] == "completed" and row["severity"] is None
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
