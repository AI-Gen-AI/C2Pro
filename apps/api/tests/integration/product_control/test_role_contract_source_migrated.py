"""TS-JV1-ROLE-SOURCE-001: D5 source authority on real migrated PostgreSQL."""

from __future__ import annotations

from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.privacy.anonymizer import PiiAnonymizerService
from src.stakeholders.adapters.persistence.role_contract_source import SqlAlchemyRoleContractSource
from src.stakeholders.application.role_contract_evidence import ContractRoleSourceUnavailable
from tests.integration.product_control.test_adr025_canonical_wbs_migrated_schema import (
    DSN,
    _project,
    session,  # noqa: F401 - migrated DB and transaction rollback, including the local test role
)

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(not DSN, reason="requires C2PRO_MIGRATED_TEST_DSN"),
]


async def _document(db: AsyncSession, tenant: UUID, project: UUID, family: str) -> UUID:
    doc = uuid4()
    await db.execute(
        text("""
        INSERT INTO public.documents (id, tenant_id, project_id, document_type, filename)
        VALUES (:d, :t, :p, :family, 'sintetico.pdf')
    """),
        {"d": doc, "t": tenant, "p": project, "family": family},
    )
    return doc


async def _revision(
    db: AsyncSession,
    tenant: UUID,
    project: UUID,
    document: UUID,
    *,
    rev_no: int,
    status: str,
    clause: str,
    body: str,
) -> tuple[UUID, UUID]:
    rev, clause_id = uuid4(), uuid4()
    values = {
        "t": tenant,
        "p": project,
        "d": document,
        "r": rev,
        "n": rev_no,
        "c": clause_id,
        "code": clause,
        "body": body,
        "state": status,
        "blob": f"{rev_no:064x}",
    }
    await db.execute(
        text("""
        INSERT INTO public.document_revisions
            (revision_id, document_id, project_id, tenant_id, rev_no, blob_hash, blob_key,
             valid_from, valid_to)
        VALUES (:r, :d, :p, :t, :n, :blob, 'sintetico.pdf', now() - interval '1 day',
                CASE WHEN :state = 'trusted' AND :n = 1 THEN now() ELSE NULL END)
    """),
        values,
    )
    await db.execute(
        text("""
        INSERT INTO public.clauses (id, tenant_id, project_id, document_id, revision_id, clause_code,
                                    full_text, extracted_entities)
        VALUES (:c, :t, :p, :d, :r, :code, :body, '{}'::jsonb)
    """),
        values,
    )
    await db.execute(
        text("""
        INSERT INTO public.document_artifacts (artifact_id, document_id, document_revision_id,
            project_id, tenant_id, payload, trust_state, lifecycle_status, artifact_version)
        VALUES (gen_random_uuid(), :d, :r, :p, :t, '{}'::jsonb, :state, 'active', :n)
    """),
        values,
    )
    return rev, clause_id


async def test_only_exact_approved_contract_clauses_are_available_to_roles(
    session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant, project = await _project(session)
    other_tenant, foreign_project = await _project(session)
    contract = await _document(session, tenant, project, "contract")
    approved_rev, approved_clause = await _revision(
        session,
        tenant,
        project,
        contract,
        rev_no=1,
        status="trusted",
        clause="4.2",
        body="El responsable de calidad recibe avisos en calidad@example.invalid.",
    )
    await _revision(
        session,
        tenant,
        project,
        contract,
        rev_no=2,
        status="proposed",
        clause="4.2",
        body="Contenido solo propuesto",
    )
    tech_spec = await _document(session, tenant, project, "technical_spec")
    await _revision(
        session,
        tenant,
        project,
        tech_spec,
        rev_no=1,
        status="trusted",
        clause="3.2",
        body="Especificación fuera del contrato",
    )
    foreign_doc = await _document(session, other_tenant, foreign_project, "contract")
    await _revision(
        session,
        other_tenant,
        foreign_project,
        foreign_doc,
        rev_no=1,
        status="trusted",
        clause="1.9",
        body="Otro proyecto y tenant",
    )

    ner = Mock()
    ner.analyze.return_value = []  # this test isolates SQL scope; NER itself has separate regressions
    monkeypatch.setattr(
        PiiAnonymizerService, "_get_required_analyzer", classmethod(lambda cls: ner)
    )
    await session.execute(
        text("CREATE ROLE c2pro_role_source_probe NOLOGIN NOSUPERUSER NOBYPASSRLS")
    )
    await session.execute(
        text("""
        GRANT SELECT ON public.documents, public.document_revisions, public.clauses,
                        public.document_artifacts TO c2pro_role_source_probe
    """)
    )
    await session.execute(text("SET LOCAL ROLE c2pro_role_source_probe"))
    await session.execute(
        text("SELECT set_config('app.current_tenant', :tenant, true)"), {"tenant": str(tenant)}
    )
    source = SqlAlchemyRoleContractSource(session)
    [excerpt] = await source.load(tenant_id=tenant, project_id=project)
    assert (
        excerpt.locator.document_id,
        excerpt.locator.revision_id,
        excerpt.locator.clause_id,
    ) == (
        contract,
        approved_rev,
        approved_clause,
    )
    assert excerpt.locator.clause == "4.2"
    assert excerpt.sanitized_text == "El responsable de calidad recibe avisos en [REDACTED]."
    ner.analyze.assert_called_once()
    with pytest.raises(ContractRoleSourceUnavailable, match="approved_contract_unavailable"):
        await source.load(tenant_id=tenant, project_id=foreign_project)
    with pytest.raises(ContractRoleSourceUnavailable, match="approved_contract_unavailable"):
        await source.load(tenant_id=other_tenant, project_id=foreign_project)
