"""D5 role proposal storage on PostgreSQL, under a non-bypass application role."""

from pathlib import Path
from runpy import run_path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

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
    assert migration["down_revision"] == "20261223_0004"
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
            project_id, tenant_id, payload, trust_state, lifecycle_status, artifact_version)
        VALUES (:a, :d, :r, :p, :t, '{}'::jsonb, :state, 'active', :n)
    """),
        values,
    )
    return rev, clause, artifact


async def _set_scope(db: AsyncSession, tenant: UUID) -> None:
    await db.execute(text("SELECT set_config('app.current_tenant', :t, true)"), {"t": str(tenant)})


@pytest.mark.asyncio
@pytest.mark.skipif(not DSN, reason="requires migrated PostgreSQL")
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
    await session.execute(
        text("CREATE ROLE c2pro_role_review_probe NOLOGIN NOSUPERUSER NOBYPASSRLS")
    )
    await session.execute(
        text("""
        GRANT SELECT ON public.documents, public.document_revisions, public.clauses,
                        public.document_artifacts, public.users TO c2pro_role_review_probe
    """)
    )
    await session.execute(
        text("""
        GRANT SELECT, INSERT, UPDATE, DELETE ON public.project_role_proposals,
            public.project_role_proposal_admissions TO c2pro_role_review_probe
    """)
    )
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
