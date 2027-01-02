"""D5 role proposal storage on PostgreSQL, under a non-bypass application role."""

import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from runpy import run_path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from src.analysis.adapters.persistence.document_artifact_repository import (
    SqlAlchemyDocumentArtifactRepository,
)
from src.analysis.application.trusted_materialization import lock_document, lock_project
from src.analysis.domain.trust import CandidateBinding
from src.health.adapters.b10_source_receipts import contract_receipt
from src.modules.hitl.adapters.persistence import resume_ownership
from src.modules.hitl.adapters.persistence.project_review_grants import ProjectReviewGrantRepository
from src.modules.hitl.application.project_review_authorization import (
    ProjectCapability,
    ProjectReviewAuthorizer,
)
from tests.integration.product_control.test_adr025_canonical_wbs_migrated_schema import (
    DSN,
    _project,
    session,  # noqa: F401 - migrated DB fixture and transaction rollback
)

_PROPOSE = text("""
    INSERT INTO public.project_role_proposals
        (tenant_id, project_id, id, role_code, document_id, revision_id, clause_id, reviewed_revisions, proposed_by)
    VALUES (:t, :p, :id, :code, :d, :r, :c, ARRAY[CAST(:r AS uuid)], :actor)
""")
_ACCEPT = text("""
    INSERT INTO public.project_role_proposal_admissions
        (tenant_id, project_id, proposal_id, role_id, role_code, accepted_by)
    VALUES (:t, :p, :id, :role, :code, :actor)
    RETURNING origin, accepted_by
""")


def test_supabase_mirror_matches_frozen_migration() -> None:
    repo = Path(__file__).resolve().parents[5]
    file = repo / "apps/api/alembic/versions/20261223_0005_role_proposal_review.py"
    migration = run_path(str(file))
    mirror = repo / "supabase/migrations" / migration["SUPABASE_MIRROR"]
    # La migracion se apoya ahora en la cabeza de la integracion, no en 20261223_0004.
    assert migration["down_revision"] == "20261229_0001"
    assert mirror.read_text() == migration["supabase_sql"]()


async def _actor(db: AsyncSession, tenant: UUID, role: str) -> UUID:
    actor = uuid4()
    await db.execute(
        text("""
        INSERT INTO public.users (id, tenant_id, email, hashed_password, role, is_active, is_verified)
        VALUES (:actor, :t, :mail, 'unused-synthetic', :role, TRUE, TRUE)
    """),
        {"actor": actor, "t": tenant, "role": role, "mail": f"{actor}@example.invalid"},
    )
    return actor


async def _revision(
    db: AsyncSession, tenant: UUID, project: UUID, document: UUID, number: int, state: str
) -> tuple[UUID, UUID, UUID]:
    rev, clause, artifact = uuid4(), uuid4(), uuid4()
    values = {
        "t": tenant,
        "p": project,
        "d": document,
        "r": rev,
        "c": clause,
        "a": artifact,
        "n": number,
        "state": state,
        "blob": f"{number:064x}",
    }
    await db.execute(
        text("""
        INSERT INTO public.document_revisions
            (revision_id, document_id, project_id, tenant_id, rev_no, blob_hash, blob_key, valid_from)
        VALUES (:r, :d, :p, :t, :n, :blob, 'synthetic.pdf', now())
    """),
        values,
    )
    await db.execute(
        text("""
        INSERT INTO public.clauses (id, tenant_id, project_id, document_id, revision_id, clause_code, full_text)
        VALUES (:c, :t, :p, :d, :r, '4.2', 'Control de calidad del proyecto sintético.')
    """),
        values,
    )
    await db.execute(
        text("""
        INSERT INTO public.document_artifacts (artifact_id, document_id, document_revision_id,
            project_id, tenant_id, payload, trust_state, lifecycle_status, artifact_version, artifact_hash)
        VALUES (:a, :d, :r, :p, :t, '{}'::jsonb, :state, 'active', :n, :blob)
    """),
        values,
    )
    return rev, clause, artifact


async def _set_scope(db: AsyncSession, tenant: UUID) -> None:
    await db.execute(text("SELECT set_config('app.current_tenant', :t, true)"), {"t": str(tenant)})


async def _review_role(db: AsyncSession, role: str = "c2pro_role_review_probe") -> None:
    await db.execute(text(f"CREATE ROLE {role} NOLOGIN NOSUPERUSER NOBYPASSRLS"))
    await db.execute(
        text(f"""
        GRANT SELECT ON public.projects, public.documents, public.document_revisions, public.clauses,
                        public.document_artifacts, public.review_items, public.users TO {role}
    """)
    )
    # PostgreSQL takes a row lock only with UPDATE privilege on at least one column. Grant no
    # table-wide mutation to this synthetic role; the application backend owns the existing tables.
    for table, column in (
        ("projects", "id"),
        ("documents", "id"),
        ("clauses", "id"),
        ("document_artifacts", "artifact_id"),
        ("review_items", "id"),
        ("users", "id"),
    ):
        await db.execute(text(f"GRANT UPDATE ({column}) ON public.{table} TO {role}"))
    await db.execute(
        text(f"""
        GRANT SELECT, INSERT, UPDATE, DELETE ON public.project_role_proposals,
            public.project_role_proposal_admissions TO {role}
    """)
    )


async def _grant_approval(db: AsyncSession, tenant: UUID, project: UUID, actor: UUID) -> UUID:
    admin = await _actor(db, tenant, "admin")
    return await ProjectReviewGrantRepository(db).grant(
        tenant_id=tenant,
        project_id=project,
        user_id=actor,
        capability=ProjectCapability.APPROVE_CANDIDATE,
        granted_by=admin,
        reason="Synthetic contractual review",
    )


def _active_transaction(db: AsyncSession, expected_tenant: UUID):
    @asynccontextmanager
    async def factory(tenant: UUID):
        assert tenant == expected_tenant
        yield db

    return factory


async def _graph_completed(
    db: AsyncSession,
    tenant: UUID,
    project: UUID,
    document: UUID,
    artifact: UUID,
    version: int,
) -> resume_ownership.Ownership:
    # Seed a synthetic graph-completion checkpoint, not a human decision or approval receipt.
    # The real HITL finalizer must write the review decision and pin, never this fixture.
    review, op, attempt, owner, analysis = (uuid4() for _ in range(5))
    values = {
        "t": tenant,
        "p": project,
        "d": document,
        "a": str(artifact),
        "v": version,
        "h": f"{version:064x}",
        "review": review,
        "op": op,
        "attempt": attempt,
        "owner": owner,
        "analysis": analysis,
        "thread": f"synthetic-{op}",
        "digest": resume_ownership.decision_hash("approve", ""),
    }
    await db.execute(
        text("""
        INSERT INTO public.review_items (id, item_id, item_type, current_status, tenant_id,
            project_id, document_id, thread_id, checkpoint_id, sla_due_date, review_metadata)
        VALUES (:review, :review, 'analysis_critique', 'PENDING_REVIEW_REQUIRED', :t,
            :p, :d, :thread, 'interrupt', now(), jsonb_build_object('candidate_binding', jsonb_build_object(
                'document_id', CAST(CAST(:d AS uuid) AS text), 'artifact_id', CAST(:a AS text),
                'artifact_version', CAST(:v AS integer), 'artifact_hash', CAST(:h AS text))))
    """),
        values,
    )
    await db.execute(
        text("""
        INSERT INTO public.resume_operations (id, tenant_id, project_id, document_id, review_row_id,
            thread_id, source_checkpoint_id, terminal_checkpoint_id, current_attempt_id, owner_token,
            fencing_token, decision_revision, decision, decision_hash, phase, lease_expires_at,
            analysis_id, created_at, updated_at)
        VALUES (:op, :t, :p, :d, :review, :thread, 'interrupt', 'terminal', :attempt, :owner,
            1, 1, 'approve', :digest, 'N17_DURABLE', clock_timestamp() + interval '5 minutes',
            :analysis, now(), now())
    """),
        values,
    )
    await db.execute(
        text("""
        INSERT INTO public.resume_operation_attempts (id, tenant_id, operation_id, owner_token,
            fencing_token, decision_revision, decision, outcome, started_at)
        VALUES (:attempt, :t, :op, :owner, 1, 1, 'approve', 'ACTIVE', now())
    """),
        values,
    )
    ownership = resume_ownership.Ownership(
        operation_id=op,
        attempt_id=attempt,
        owner_token=owner,
        fencing_token=1,
        decision_revision=1,
        tenant_id=tenant,
        review_row_id=review,
        decision="approve",
        phase=resume_ownership.Phase.N17_DURABLE,
        source_checkpoint_id="interrupt",
        terminal_checkpoint_id="terminal",
        analysis_id=analysis,
        project_id=project,
        document_id=document,
        failure_count=0,
    )

    marker = await resume_ownership.mark_graph_completed(
        ownership=ownership,
        terminal_checkpoint_id="terminal",
        document_id=str(document),
        session_factory=_active_transaction(db, tenant),
    )
    assert marker is not None and marker.project_id == project
    return replace(ownership, phase=resume_ownership.Phase.GRAPH_COMPLETED)


async def _finalize(
    db: AsyncSession,
    ownership: resume_ownership.Ownership,
    actor: UUID,
    grant: UUID,
) -> None:
    await db.execute(text("SET LOCAL TIME ZONE 'UTC'"))
    proof = await ProjectReviewAuthorizer(db).require(
        tenant_id=ownership.tenant_id,
        user_id=actor,
        project_id=ownership.project_id,
        capability=ProjectCapability.APPROVE_CANDIDATE,
        lock=True,
    )
    assert proof.enforced and proof.grant_id == grant

    await resume_ownership.finalize_v3(
        ownership=ownership,
        review_row_id=ownership.review_row_id,
        approved=True,
        approved_by="Synthetic authorized reviewer",
        feedback="",
        document_id=ownership.document_id,
        session_factory=_active_transaction(db, ownership.tenant_id),
    )


@pytest.mark.asyncio
@pytest.mark.skipif(not DSN, reason="requires migrated PostgreSQL (C2PRO_MIGRATED_TEST_DSN)")
async def test_proposal_is_not_a_role_until_same_project_editor_accepts_current_evidence(
    session: AsyncSession,
) -> None:
    outsider, outside_project = await _project(session)
    tenant, project = await _project(session)
    _same, sibling = await _project(session)
    await session.execute(
        text("UPDATE public.projects SET tenant_id = :t WHERE id = :p"), {"t": tenant, "p": sibling}
    )
    actor, viewer = await _actor(session, tenant, "user"), await _actor(session, tenant, "viewer")
    doc, proposal, role = uuid4(), uuid4(), uuid4()
    await session.execute(
        text("""
        INSERT INTO public.documents (id, tenant_id, project_id, document_type, filename)
        VALUES (:d, :t, :p, 'contract', 'synthetic.pdf')
    """),
        {"d": doc, "t": tenant, "p": project},
    )
    r1, c1, a1 = await _revision(session, tenant, project, doc, 1, "trusted")
    await session.execute(
        text("UPDATE public.document_revisions SET valid_to = now() WHERE revision_id = :r"),
        {"r": r1},
    )
    r2, c2, a2 = await _revision(session, tenant, project, doc, 2, "proposed")
    grant = await _grant_approval(session, tenant, project, actor)
    review = await _graph_completed(session, tenant, project, doc, a1, 1)
    await _review_role(session)
    await session.execute(text("SET LOCAL ROLE c2pro_role_review_probe"))
    await _set_scope(session, tenant)
    args = {
        "t": tenant,
        "p": project,
        "id": proposal,
        "code": "quality",
        "d": doc,
        "r": r1,
        "c": c1,
        "actor": actor,
        "role": role,
    }
    # A trusted active artifact with no final human approval is not contractual authority.
    with pytest.raises(DBAPIError, match="Approved role proposal evidence has changed"):
        async with session.begin_nested():
            await session.execute(_PROPOSE, args)
    assert await contract_receipt(session, tenant, project, r1, datetime.now(UTC)) is None
    await session.execute(text("RESET ROLE"))
    await _finalize(session, review, actor, grant)
    assert await contract_receipt(session, tenant, project, r1, datetime.now(UTC)) is not None
    for field, wrong in (("artifact_hash", "0" * 64), ("artifact_version", "700")):
        diagnostic = await session.begin_nested()
        try:
            await session.execute(
                text("""
                UPDATE public.review_items SET review_metadata = jsonb_set(
                    review_metadata, ARRAY['candidate_binding', CAST(:field AS text)], to_jsonb(CAST(:wrong AS text)))
                WHERE id = :r
            """),
                {"r": review.review_row_id, "field": field, "wrong": wrong},
            )
            assert await contract_receipt(session, tenant, project, r1, datetime.now(UTC)) is None
            await session.execute(text("SET LOCAL ROLE c2pro_role_review_probe"))
            with pytest.raises(DBAPIError, match="Approved role proposal evidence has changed"):
                async with session.begin_nested():
                    await session.execute(_PROPOSE, args)
        finally:
            await diagnostic.rollback()
    duplicate = await session.begin_nested()
    try:
        second_review = await _graph_completed(session, tenant, project, doc, a1, 1)
        await _finalize(session, second_review, actor, grant)
        assert await contract_receipt(session, tenant, project, r1, datetime.now(UTC)) is None
        await session.execute(text("SET LOCAL ROLE c2pro_role_review_probe"))
        with pytest.raises(DBAPIError, match="Approved role proposal evidence has changed"):
            async with session.begin_nested():
                await session.execute(_PROPOSE, args)
    finally:
        await duplicate.rollback()
    await session.execute(text("SET LOCAL ROLE c2pro_role_review_probe"))
    await session.execute(_PROPOSE, args)
    assert (
        await session.scalar(text("SELECT count(*) FROM public.project_role_proposal_admissions"))
        == 0
    )
    with pytest.raises(DBAPIError, match="Approved role proposal evidence has changed"):
        async with session.begin_nested():
            await session.execute(_PROPOSE, {**args, "id": uuid4(), "r": r2, "c": c2})
    with pytest.raises(DBAPIError, match="An active project editor is required"):
        async with session.begin_nested():
            await session.execute(_ACCEPT, {**args, "actor": viewer})
    with pytest.raises(DBAPIError, match="Role proposal unavailable"):
        async with session.begin_nested():
            await session.execute(_ACCEPT, {**args, "p": sibling})
    with pytest.raises(DBAPIError, match="Role proposal unavailable"):
        async with session.begin_nested():
            await session.execute(_ACCEPT, {**args, "code": "site_safety"})
    assert (await session.execute(_ACCEPT, args)).one() == ("propuesto por C2Pro", actor)
    with pytest.raises(DBAPIError, match="duplicate key"):
        async with session.begin_nested():
            await session.execute(_ACCEPT, {**args, "role": uuid4()})
    duplicate_code = {**args, "id": uuid4(), "role": uuid4()}
    await session.execute(_PROPOSE, duplicate_code)
    with pytest.raises(DBAPIError, match="duplicate key"):
        async with session.begin_nested():
            await session.execute(_ACCEPT, duplicate_code)
    stale = {**args, "id": uuid4(), "code": "operations_handover", "role": uuid4()}
    await session.execute(_PROPOSE, stale)
    assert (
        await session.execute(
            text("UPDATE public.project_role_proposals SET role_code = 'release_governance'")
        )
    ).rowcount == 0
    assert (
        await session.execute(text("DELETE FROM public.project_role_proposal_admissions"))
    ).rowcount == 0

    await session.execute(text("SELECT set_config('app.current_tenant', '', true)"))
    assert await session.scalar(text("SELECT count(*) FROM public.project_role_proposals")) == 0
    assert (
        await session.scalar(text("SELECT count(*) FROM public.project_role_proposal_admissions"))
        == 0
    )
    await _set_scope(session, outsider)
    assert await session.scalar(text("SELECT count(*) FROM public.project_role_proposals")) == 0
    assert (
        await session.scalar(text("SELECT count(*) FROM public.project_role_proposal_admissions"))
        == 0
    )
    with pytest.raises(DBAPIError, match="Role proposal unavailable"):
        async with session.begin_nested():
            await session.execute(_ACCEPT, {**args, "t": outsider, "p": outside_project})

    await session.execute(text("RESET ROLE"))
    await session.execute(
        text(
            "UPDATE public.document_artifacts SET lifecycle_status = 'superseded' WHERE artifact_id = :a"
        ),
        {"a": a1},
    )
    await session.execute(
        text("UPDATE public.document_artifacts SET trust_state = 'trusted' WHERE artifact_id = :a"),
        {"a": a2},
    )
    await session.execute(text("SET LOCAL ROLE c2pro_role_review_probe"))
    await _set_scope(session, tenant)
    with pytest.raises(DBAPIError, match="Approved role proposal evidence has changed"):
        async with session.begin_nested():
            await session.execute(_ACCEPT, stale)
    assert (
        await session.scalar(text("SELECT count(*) FROM public.project_role_proposal_admissions"))
        == 1
    )


async def _wait_on_transaction(db: AsyncSession, pid: int, blocked: asyncio.Task) -> None:
    # Observe PostgreSQL's lock graph, not a timing assumption based on a fixed sleep.
    async with asyncio.timeout(5):
        while not await db.scalar(
            text("SELECT pg_backend_pid() = ANY(pg_blocking_pids(:p))"), {"p": pid}
        ):
            if blocked.done():
                await blocked
                pytest.fail(
                    "concurrent operation reached a result without waiting for the other transaction"
                )
            await asyncio.sleep(0.025)


@pytest.mark.asyncio
@pytest.mark.skipif(not DSN, reason="requires migrated PostgreSQL (C2PRO_MIGRATED_TEST_DSN)")
@pytest.mark.parametrize("change", ["contract_replacement", "editor_inactive"])
@pytest.mark.parametrize("admission_first", [False, True])
async def test_admission_revalidates_and_holds_contract_and_editor_authority_until_close(
    change: str,
    admission_first: bool,
) -> None:
    assert DSN is not None
    engine = create_async_engine(DSN.replace("postgresql://", "postgresql+asyncpg://", 1))
    role = f"c2pro_role_review_{uuid4().hex[:16]}"
    try:
        async with AsyncSession(engine) as setup, setup.begin():
            tenant, project = await _project(setup)
            editor = await _actor(setup, tenant, "user")
            reviewer = await _actor(setup, tenant, "user")
            grant = await _grant_approval(setup, tenant, project, reviewer)
            doc = uuid4()
            await setup.execute(
                text("""
                INSERT INTO public.documents (id, tenant_id, project_id, document_type, filename)
                VALUES (:d, :t, :p, 'contract', 'synthetic.pdf')
            """),
                {"d": doc, "t": tenant, "p": project},
            )
            r1, c1, a1 = await _revision(setup, tenant, project, doc, 1, "trusted")
            await setup.execute(
                text(
                    "UPDATE public.document_revisions SET valid_to = now() WHERE revision_id = :r"
                ),
                {"r": r1},
            )
            r2, _, a2 = await _revision(setup, tenant, project, doc, 2, "proposed")
            reviewed = await _graph_completed(setup, tenant, project, doc, a1, 1)
            replacement = await _graph_completed(setup, tenant, project, doc, a2, 2)
            await _finalize(setup, reviewed, reviewer, grant)
            await _review_role(setup, role)
            args = {
                "t": tenant,
                "p": project,
                "id": uuid4(),
                "code": "quality",
                "d": doc,
                "r": r1,
                "c": c1,
                "actor": editor,
                "role": uuid4(),
            }
            await setup.execute(text(f"SET LOCAL ROLE {role}"))
            await setup.execute(_PROPOSE, args)
        async with AsyncSession(engine) as writer, AsyncSession(engine) as reader:

            async def change_source() -> None:
                if change == "contract_replacement":
                    assert await lock_document(writer, tenant_id=tenant, document_id=doc)
                    assert await lock_project(writer, tenant_id=tenant, project_id=project)
                    # Real artifact replacement (the promotion part of N17) and real finalization.
                    await SqlAlchemyDocumentArtifactRepository(writer).commit_candidate(
                        CandidateBinding(
                            document_id=doc,
                            artifact_id=a2,
                            artifact_version=2,
                            artifact_hash=f"{2:064x}",
                        ),
                        tenant_id=tenant,
                    )
                    await _finalize(writer, replacement, reviewer, grant)
                else:
                    await writer.execute(
                        text("UPDATE public.users SET is_active = false WHERE id = :u"),
                        {"u": editor},
                    )

            await _set_scope(writer, tenant)
            await _set_scope(reader, tenant)
            await reader.execute(text(f"SET LOCAL ROLE {role}"))
            await reader.execute(text("SET LOCAL statement_timeout TO '15s'"))
            await writer.execute(text("SET LOCAL statement_timeout TO '15s'"))
            if admission_first:
                assert (await reader.execute(_ACCEPT, args)).one() == (
                    "propuesto por C2Pro",
                    editor,
                )
                pid = await writer.scalar(text("SELECT pg_backend_pid()"))
                assert pid is not None
                waiting = asyncio.create_task(change_source())
                try:
                    await _wait_on_transaction(reader, pid, waiting)
                    await reader.rollback()
                    await asyncio.wait_for(waiting, timeout=10)
                    await writer.commit()
                finally:
                    if not waiting.done():
                        waiting.cancel()
                        await asyncio.gather(waiting, return_exceptions=True)
            else:
                await change_source()
                pid = await reader.scalar(text("SELECT pg_backend_pid()"))
                assert pid is not None
                waiting = asyncio.create_task(reader.execute(_ACCEPT, args))
                expected = (
                    "Approved role proposal evidence has changed"
                    if change == "contract_replacement"
                    else "An active project editor is required"
                )
                try:
                    await _wait_on_transaction(writer, pid, waiting)
                    await writer.commit()
                    with pytest.raises(DBAPIError, match=expected):
                        await asyncio.wait_for(waiting, timeout=10)
                finally:
                    if not waiting.done():
                        waiting.cancel()
                        await asyncio.gather(waiting, return_exceptions=True)
                    await reader.rollback()
            await _set_scope(reader, tenant)
            await reader.execute(text(f"SET LOCAL ROLE {role}"))
            assert (
                await reader.scalar(
                    text("SELECT count(*) FROM public.project_role_proposal_admissions")
                )
                == 0
            )
            if change == "contract_replacement":
                assert (
                    await contract_receipt(reader, tenant, project, r1, datetime.now(UTC)) is None
                )
                assert (
                    await contract_receipt(reader, tenant, project, r2, datetime.now(UTC))
                    is not None
                )
    finally:
        async with AsyncSession(engine) as cleanup, cleanup.begin():
            if await cleanup.scalar(
                text("SELECT 1 FROM pg_roles WHERE rolname = :role"), {"role": role}
            ):
                await cleanup.execute(text(f"DROP OWNED BY {role}"))
                await cleanup.execute(text(f"DROP ROLE {role}"))
        await engine.dispose()
