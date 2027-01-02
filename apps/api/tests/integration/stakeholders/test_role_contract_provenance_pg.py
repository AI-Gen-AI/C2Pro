"""Exact D5 source preconditions against migrated PostgreSQL, with synthetic rows only."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from dataclasses import replace
from hashlib import sha256
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from src.stakeholders.adapters.persistence.role_contract_provenance import (
    ExpectedClause,
    ExpectedContract,
    RoleContractProvenanceUnavailable,
    require_locked_role_contract_provenance,
)

_DSN = os.getenv("C2PRO_ROLE_SOURCE_TEST_DSN")
if os.getenv("C2PRO_REQUIRE_ROLE_SOURCE_TEST_DSN") == "1" and not _DSN:
    pytest.fail("C2PRO_ROLE_SOURCE_TEST_DSN is required", pytrace=False)
pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(not _DSN, reason="requires migrated PostgreSQL (C2PRO_ROLE_SOURCE_TEST_DSN)"),
]


async def _scope(db: AsyncSession, tenant: UUID) -> None:
    await db.execute(text("SELECT set_config('app.current_tenant', :t, true)"), {"t": str(tenant)})


async def _project(db: AsyncSession, tenant: UUID, *, new_tenant: bool = True) -> UUID:
    project = uuid4()
    if new_tenant:
        await db.execute(
            text("""
            INSERT INTO public.tenants (id, name, slug, subscription_plan)
            VALUES (:t, 'prueba sintética', :slug, 'free')
        """),
            {"t": tenant, "slug": f"d5-{tenant}"},
        )
    await _scope(db, tenant)
    await db.execute(
        text("""
        INSERT INTO public.projects (id, tenant_id, name, project_type, status, currency)
        VALUES (:p, :t, 'obra sintética', 'construction', 'active', 'EUR')
    """),
        {"t": tenant, "p": project},
    )
    return project


async def _version(
    db: AsyncSession,
    tenant: UUID,
    project: UUID,
    bodies: list[str | None],
    *,
    document: UUID | None = None,
    version: int = 1,
    state: str = "trusted",
    family: str = "contract",
    actual_blob_sha256: str | None = None,
) -> ExpectedContract:
    if document is None:
        document = uuid4()
        await db.execute(
            text("""
            INSERT INTO public.documents (id, tenant_id, project_id, document_type, filename)
            VALUES (:d, :t, :p, :family, 'fixture.docx')
        """),
            {"d": document, "t": tenant, "p": project, "family": family},
        )
    revision, artifact = uuid4(), uuid4()
    blob_digest = actual_blob_sha256 or sha256(revision.bytes).hexdigest()
    artifact_digest = sha256(artifact.bytes).hexdigest()
    params = {
        "t": tenant,
        "p": project,
        "d": document,
        "r": revision,
        "a": artifact,
        "v": version,
        "blob": blob_digest,
        "digest": artifact_digest,
        "state": state,
    }
    await db.execute(
        text("""
        INSERT INTO public.document_revisions
            (revision_id, document_id, project_id, tenant_id, rev_no, blob_hash, blob_key, valid_from, valid_to)
        VALUES (:r, :d, :p, :t, :v, :blob, 'fixture.docx',
                clock_timestamp() - (CAST(:v AS integer) * interval '1 day'), clock_timestamp() - (CAST(:v AS integer) * interval '1 day') + interval '1 hour')
    """),
        params,
    )
    clauses = tuple(
        ExpectedClause(uuid4(), sha256((body or "").encode()).hexdigest()) for body in bodies
    )
    if clauses:
        await db.execute(
            text("""
            INSERT INTO public.clauses (id, tenant_id, project_id, document_id, revision_id, clause_code, full_text)
            VALUES (:c, :t, :p, :d, :r, '4.2', :body)
        """),
            [
                {**params, "c": c.clause_id, "body": body}
                for c, body in zip(clauses, bodies, strict=True)
            ],
        )
    await db.execute(
        text("""
        INSERT INTO public.document_artifacts (artifact_id, document_id, document_revision_id,
            project_id, tenant_id, payload, trust_state, lifecycle_status, artifact_version, artifact_hash)
        VALUES (:a, :d, :r, :p, :t, '{}'::jsonb, :state, 'active', :v, :digest)
    """),
        params,
    )
    return ExpectedContract(
        document, revision, blob_digest, artifact, version, artifact_digest, clauses
    )


async def _limited_role(db: AsyncSession) -> None:
    # Fixed name, role changes roll back with the fixture. UPDATE privileges are
    # required for SELECT FOR SHARE; no statement under this role writes rows.
    await db.execute(text("CREATE ROLE c2pro_d5_source_test NOLOGIN NOSUPERUSER NOBYPASSRLS"))
    await db.execute(
        text("""
        GRANT SELECT, UPDATE ON public.documents, public.document_revisions,
            public.clauses, public.document_artifacts TO c2pro_d5_source_test
    """)
    )
    await db.execute(text("SET LOCAL ROLE c2pro_d5_source_test"))
    assert await db.scalar(
        text("SELECT NOT rolbypassrls AND NOT rolsuper FROM pg_roles WHERE rolname = current_user")
    )


@pytest_asyncio.fixture
async def db() -> AsyncIterator[AsyncSession]:
    assert _DSN
    engine = create_async_engine(
        _DSN.replace("postgresql://", "postgresql+asyncpg://", 1), hide_parameters=True
    )
    try:
        async with AsyncSession(engine) as session, session.begin():
            try:
                yield session
            finally:
                await session.rollback()
    finally:
        await engine.dispose()


async def test_only_exact_current_contract_and_matching_project_context(db: AsyncSession) -> None:
    tenant, foreign_tenant = uuid4(), uuid4()
    project = await _project(db, tenant)
    other_project = await _project(db, tenant, new_tenant=False)
    foreign_project = await _project(db, foreign_tenant)
    foreign = await _version(db, foreign_tenant, foreign_project, ["No pertenece al ámbito"])
    await _scope(db, tenant)
    trusted = await _version(db, tenant, project, ["Designación sintética"])
    pending = await _version(
        db,
        tenant,
        project,
        ["Pendiente"],
        document=trusted.document_id,
        version=2,
        state="proposed",
    )
    spec = await _version(db, tenant, project, ["Otra familia"], family="technical_spec")
    await _limited_role(db)
    assert (
        await require_locked_role_contract_provenance(
            db, tenant_id=tenant, project_id=project, expected=(trusted,)
        )
        is None
    )
    for t, p, source in [
        (tenant, project, pending),
        (tenant, project, spec),
        (tenant, other_project, trusted),
        (tenant, project, foreign),
        (foreign_tenant, foreign_project, foreign),
        (tenant, project, replace(trusted, artifact_version=3)),
        (tenant, project, replace(trusted, artifact_sha256="a" * 64)),
        (tenant, project, replace(trusted, blob_sha256="a" * 64)),
    ]:
        with pytest.raises(
            RoleContractProvenanceUnavailable, match="^approved_contract_unavailable$"
        ):
            await require_locked_role_contract_provenance(
                db, tenant_id=t, project_id=p, expected=(source,)
            )


@pytest.mark.parametrize("missing_body", [None, "", " \n\t", "\u00a0\u200b\ufeff"])
async def test_empty_clause_never_returns_partial_result(
    db: AsyncSession, missing_body: str | None
) -> None:
    tenant = uuid4()
    project = await _project(db, tenant)
    binding = await _version(db, tenant, project, ["Válida", missing_body])
    with pytest.raises(RoleContractProvenanceUnavailable, match="^contract_clause_unavailable$"):
        await require_locked_role_contract_provenance(
            db, tenant_id=tenant, project_id=project, expected=(binding,)
        )


async def test_no_extracted_clauses_or_changed_or_omitted_manifest_rejected(
    db: AsyncSession,
) -> None:
    tenant = uuid4()
    project = await _project(db, tenant)
    no_rows = await _version(db, tenant, project, [])
    source = await _version(db, tenant, project, ["Sintética 1", "Sintética 2"])
    with pytest.raises(RoleContractProvenanceUnavailable, match="^contract_manifest_incomplete$"):
        await require_locked_role_contract_provenance(
            db, tenant_id=tenant, project_id=project, expected=(no_rows,)
        )
    for binding in (
        replace(no_rows, clauses=source.clauses),
        replace(source, clauses=source.clauses[:1]),
        replace(
            source, clauses=(replace(source.clauses[0], text_sha256="a" * 64), source.clauses[1])
        ),
    ):
        with pytest.raises(
            RoleContractProvenanceUnavailable, match="^contract_clause_manifest_mismatch$"
        ):
            await require_locked_role_contract_provenance(
                db, tenant_id=tenant, project_id=project, expected=(binding,)
            )


async def test_boundary_limits_apply_across_contracts(db: AsyncSession) -> None:
    tenant = uuid4()
    project = await _project(db, tenant)
    exact_a = await _version(db, tenant, project, ["ñ" * 12_000] * 5)
    exact_b = await _version(
        db, tenant, project, ["Ω" * 12_000] * 4 + ["日" * 11_890] + ["x"] * 110
    )
    await require_locked_role_contract_provenance(
        db, tenant_id=tenant, project_id=project, expected=(exact_a, exact_b)
    )
    extra_chars = await _version(db, tenant, project, ["Ω" * 12_000] * 4 + ["日" * 11_892])
    extra_clause = await _version(db, tenant, project, ["x"] * 116)
    too_long = await _version(db, tenant, project, ["ñ" * 12_001])
    for bindings in (
        (exact_a, extra_chars, await _version(db, tenant, project, ["x"] * 109)),
        (exact_a, extra_clause),
        (too_long,),
    ):
        with pytest.raises(RoleContractProvenanceUnavailable, match="^contract_source_too_large$"):
            await require_locked_role_contract_provenance(
                db, tenant_id=tenant, project_id=project, expected=bindings
            )


async def test_unicode_ocr_and_confidential_text_do_not_leave_the_db_result(
    db: AsyncSession, caplog: pytest.LogCaptureFixture
) -> None:
    tenant = uuid4()
    project = await _project(db, tenant)
    corpus = [
        "⟦Nömbré Sintético⟧, Av. Lugar Irreal 00, a@invalid.example",
        "lD C0NF-THETA-113, 0CR d3f0rmad0",
        "عنوان تجريبي 故事假名",
        "internal bid X-FALSE-842",
    ]
    binding = await _version(db, tenant, project, corpus)
    result = await require_locked_role_contract_provenance(
        db, tenant_id=tenant, project_id=project, expected=(binding,)
    )
    assert result is None
    with pytest.raises(RoleContractProvenanceUnavailable) as error:
        await require_locked_role_contract_provenance(
            db,
            tenant_id=tenant,
            project_id=project,
            expected=(replace(binding, clauses=binding.clauses[:1]),),
        )
    assert all(value not in (repr(result) + str(error.value) + caplog.text) for value in corpus)


async def test_live_trust_writer_and_reader_serialize_and_stale_binding_is_refused() -> None:
    from sqlalchemy.exc import DBAPIError

    from src.analysis.adapters.persistence.document_artifact_repository import (
        SqlAlchemyDocumentArtifactRepository,
    )
    from src.analysis.domain.contracts import DocumentArtifact
    from src.core.tenants.types import TenantId
    from src.temporal.adapters.persistence import (
        models as temporal_models,  # noqa: F401 - register revision FK
    )

    assert _DSN
    engine = create_async_engine(
        _DSN.replace("postgresql://", "postgresql+asyncpg://", 1), hide_parameters=True
    )
    tenant = uuid4()
    try:
        async with AsyncSession(engine) as seed, seed.begin():
            project = await _project(seed, tenant)
            original = await _version(seed, tenant, project, ["Versión original sintética"])
            proposed = await _version(
                seed,
                tenant,
                project,
                ["Nueva versión sintética"],
                document=original.document_id,
                version=2,
                state="proposed",
            )

        async def publish(writer: AsyncSession) -> None:
            await _scope(writer, tenant)
            await writer.execute(text("SET LOCAL lock_timeout = '150ms'"))
            await SqlAlchemyDocumentArtifactRepository(writer).save(
                DocumentArtifact(
                    document_id=str(original.document_id),
                    document_revision_id=str(proposed.revision_id),
                    doc_type="contract",
                ),
                project_id=project,
                tenant_id=TenantId(tenant),
            )

        # Reader first: the real trust writer cannot supersede the locked row.
        async with AsyncSession(engine) as reader, reader.begin():
            await _scope(reader, tenant)
            await require_locked_role_contract_provenance(
                reader, tenant_id=tenant, project_id=project, expected=(original,)
            )
            with pytest.raises(DBAPIError) as error:
                async with AsyncSession(engine) as writer, writer.begin():
                    await publish(writer)
            assert getattr(error.value.orig, "sqlstate", None) == "55P03"

        # Writer first: no stale proof during an in-flight publish. Rolling back
        # that writer preserves the exact old proof; committing invalidates it.
        async with AsyncSession(engine) as writer, writer.begin():
            await publish(writer)
            with pytest.raises(
                RoleContractProvenanceUnavailable, match="^contract_source_check_failed$"
            ):
                async with AsyncSession(engine) as reader, reader.begin():
                    await _scope(reader, tenant)
                    await require_locked_role_contract_provenance(
                        reader, tenant_id=tenant, project_id=project, expected=(original,)
                    )
            await writer.rollback()
        async with AsyncSession(engine) as reader, reader.begin():
            await _scope(reader, tenant)
            await require_locked_role_contract_provenance(
                reader, tenant_id=tenant, project_id=project, expected=(original,)
            )
        async with AsyncSession(engine) as writer, writer.begin():
            await publish(writer)
        async with AsyncSession(engine) as reader, reader.begin():
            await _scope(reader, tenant)
            with pytest.raises(
                RoleContractProvenanceUnavailable, match="^approved_contract_unavailable$"
            ):
                await require_locked_role_contract_provenance(
                    reader, tenant_id=tenant, project_id=project, expected=(original,)
                )
            activated = (
                await reader.execute(
                    text("""
                SELECT artifact_id, artifact_version, artifact_hash FROM public.document_artifacts
                WHERE document_id = :d AND trust_state = 'trusted' AND lifecycle_status = 'active'
            """),
                    {"d": original.document_id},
                )
            ).one()
            fresh = replace(
                proposed,
                artifact_id=activated.artifact_id,
                artifact_version=activated.artifact_version,
                artifact_sha256=activated.artifact_hash,
            )
            await require_locked_role_contract_provenance(
                reader, tenant_id=tenant, project_id=project, expected=(fresh,)
            )
    finally:
        try:
            async with AsyncSession(engine) as cleanup, cleanup.begin():
                await _scope(cleanup, tenant)
                for statement in (
                    "DELETE FROM public.document_artifacts WHERE tenant_id = :t",
                    "DELETE FROM public.clauses WHERE tenant_id = :t",
                    "DELETE FROM public.document_revisions WHERE tenant_id = :t",
                    "DELETE FROM public.documents WHERE tenant_id = :t",
                    "DELETE FROM public.projects WHERE tenant_id = :t",
                    "DELETE FROM public.tenants WHERE id = :t",
                ):
                    await cleanup.execute(text(statement), {"t": tenant})
        finally:
            await engine.dispose()


async def test_bad_manifest_and_no_transaction_fail_before_checking_source(
    db: AsyncSession,
) -> None:
    tenant = uuid4()
    project = await _project(db, tenant)
    source = await _version(db, tenant, project, ["Sintética"])
    for message, bindings in (
        ("contract_manifest_ambiguous", (source, source)),
        ("contract_manifest_ambiguous", (replace(source, clauses=source.clauses * 2),)),
        ("contract_manifest_invalid", (replace(source, artifact_version=0),)),
        ("contract_manifest_invalid", (replace(source, artifact_sha256="no es un hash"),)),
    ):
        with pytest.raises(RoleContractProvenanceUnavailable, match=f"^{message}$"):
            await require_locked_role_contract_provenance(
                db, tenant_id=tenant, project_id=project, expected=bindings
            )
    async with AsyncSession() as not_started:
        with pytest.raises(
            RoleContractProvenanceUnavailable, match="^contract_source_transaction_required$"
        ):
            await require_locked_role_contract_provenance(
                not_started, tenant_id=tenant, project_id=project, expected=(source,)
            )


async def test_clause_limit_checks_real_rows_not_only_manifest(db: AsyncSession) -> None:
    tenant = uuid4()
    project = await _project(db, tenant)
    actual = await _version(db, tenant, project, ["Sintética"] * 121)
    assert len(actual.clauses) == 121
    with pytest.raises(RoleContractProvenanceUnavailable, match="^contract_source_too_large$"):
        await require_locked_role_contract_provenance(
            db,
            tenant_id=tenant,
            project_id=project,
            expected=(replace(actual, clauses=actual.clauses[:120]),),
        )


async def test_modified_clause_same_revision_and_artifact_is_not_original_source(
    db: AsyncSession,
) -> None:
    tenant = uuid4()
    project = await _project(db, tenant)
    source = await _version(db, tenant, project, ["Aprobación sintética anotada"])
    await db.execute(
        text("UPDATE public.clauses SET full_text = :body WHERE id = :c"),
        {"body": "Texto sintético reemplazado", "c": source.clauses[0].clause_id},
    )
    with pytest.raises(
        RoleContractProvenanceUnavailable, match="^contract_clause_manifest_mismatch$"
    ):
        await require_locked_role_contract_provenance(
            db, tenant_id=tenant, project_id=project, expected=(source,)
        )
