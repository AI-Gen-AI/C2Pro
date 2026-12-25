"""Real D5 closed source over migrated PostgreSQL and a synthetic parsed PDF."""

from __future__ import annotations

import json
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pymupdf
import pytest
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from src.config import settings
from src.core.auth.models import UserRole
from src.core.auth.service import create_access_token
from src.core.database import close_db, init_db
from src.core.middleware.tenant_isolation import TenantIsolationMiddleware
from src.core.tasks.ingestion_tasks import _extract_contract_clauses
from src.core.tenants.types import require_tenant_id
from src.documents.adapters.parsers.composite_file_parser import CompositeFileParser
from src.documents.adapters.persistence.sqlalchemy_document_repository import (
    SqlAlchemyDocumentRepository,
)
from src.documents.application.document_coverage import record_revision_parsed_text_digest
from src.documents.application.page_span_lineage import record_revision_page_spans
from src.documents.application.parse_document_use_case import _extract_parsed_text
from src.documents.application.revision_clauses import persist_revision_clauses
from src.documents.domain.models import Document, DocumentStatus, DocumentType
from src.stakeholders.adapters.http.role_contract_router import router as role_contract_router
from src.stakeholders.adapters.persistence.role_contract_provenance import (
    RoleContractProvenanceUnavailable,
)
from src.stakeholders.adapters.persistence.role_contract_registry import (
    ActivationReason,
    ContractRevisionSelection,
    RevocationReason,
    RoleContractPermissionRequired,
    RoleContractRegistry,
)
from src.stakeholders.application.role_contract_evidence import (
    ContractRoleEvidence,
    ContractRoleLabel,
    ContractRoleLocation,
)
from tests.integration.product_control.test_role_contract_provenance_pg import (
    _DSN,
    _project,
    _scope,
    _version,
)
from tests.integration.product_control.test_role_contract_provenance_pg import db as db
from tests.integration.product_control.test_role_contract_provenance_pg import (
    pytestmark as pytestmark,
)

_SECRET = "NOMBRE_INVENTADO_TERMINO_RESERVADO_4029"


async def _user(db: AsyncSession, tenant: UUID, *, role: str = "user", active: bool = True) -> UUID:
    actor = uuid4()
    await db.execute(
        text("""
        INSERT INTO public.users (id, tenant_id, email, role, is_active)
        VALUES (:u, :t, :email, :role, :active)
    """),
        {
            "u": actor,
            "t": tenant,
            "email": f"{actor}@example.invalid",
            "role": role,
            "active": active,
        },
    )
    return actor


async def _grant(db: AsyncSession, tenant: UUID, project: UUID, actor: UUID) -> None:
    await db.execute(
        text("""
        INSERT INTO public.project_role_contract_administrators (tenant_id, project_id, user_id)
        VALUES (:t, :p, :u)
    """),
        {"t": tenant, "p": project, "u": actor},
    )


async def _pdf_source(
    db: AsyncSession,
    tenant: UUID,
    project: UUID,
    path: Path,
) -> tuple[ContractRevisionSelection, tuple[ContractRoleEvidence, ...]]:
    with pymupdf.open() as pdf:
        for line in (
            "Clause 1: Se designa como responsable de calidad.",
            f"Clause 2: No se designa como contratista. {_SECRET}.",
            "Clause 3: The designated role is operations handover lead.",
        ):
            pdf.new_page().insert_text((64, 80), line)
        pdf.save(path)
    blob = sha256(path.read_bytes()).hexdigest()
    source = await _version(db, tenant, project, [], actual_blob_sha256=blob)
    doc = Document(
        id=source.document_id,
        tenant_id=tenant,
        project_id=project,
        document_type=DocumentType.CONTRACT,
        upload_status=DocumentStatus.UPLOADED,
        filename="synthetic.pdf",
        file_format=".pdf",
    )
    payload = await CompositeFileParser.create().parse_document_file(doc, path)
    parsed = _extract_parsed_text(payload)
    revision = source.revision_id
    metadata = {"parsed_text": parsed, "parsed_text_revision_id": str(revision)}
    record_revision_parsed_text_digest(metadata, parsed_text=parsed, revision_id=revision)
    record_revision_page_spans(
        metadata,
        parsed_payload=payload,
        parsed_text=parsed,
        revision_id=revision,
        blob_hash=blob,
    )
    await db.execute(
        text("""
        UPDATE public.documents SET file_format = '.pdf', document_metadata = CAST(:metadata AS jsonb)
        WHERE id = :d
    """),
        {"metadata": json.dumps(metadata), "d": doc.id},
    )
    rows = _extract_contract_clauses(
        document_id=doc.id,
        project_id=project,
        tenant_id=require_tenant_id(tenant),
        parsed_text=parsed,
        parsed_payload=payload,
        revision_id=revision,
    )
    assert len(rows) == 3
    result = await persist_revision_clauses(
        SqlAlchemyDocumentRepository(db),
        tenant_id=require_tenant_id(tenant),
        document_id=doc.id,
        revision_id=revision,
        extracted=rows,
    )
    await db.flush()
    assert result.inserted == 3
    rows = result.clauses
    return (
        ContractRevisionSelection(doc.id, revision, tuple(row.id for row in rows)),
        (
            ContractRoleEvidence(ContractRoleLabel.QUALITY, ContractRoleLocation(rows[0].id, 1)),
            ContractRoleEvidence(
                ContractRoleLabel.OPERATIONS_HANDOVER, ContractRoleLocation(rows[2].id, 3)
            ),
        ),
    )


async def test_pdf_activation_revalidation_revocation_and_audit(
    db: AsyncSession, tmp_path: Path
) -> None:
    tenant = uuid4()
    project = await _project(db, tenant)
    actor = await _user(db, tenant, role="user")
    other_actor = await _user(db, tenant, role="admin")
    await _grant(db, tenant, project, actor)
    selection, output = await _pdf_source(db, tenant, project, tmp_path / "fixture.pdf")
    registry = RoleContractRegistry(db)
    args = {"tenant_id": tenant, "project_id": project, "actor_id": actor}
    with pytest.raises(RoleContractProvenanceUnavailable, match="contract_activation_unavailable"):
        await registry.load(**args)
    with pytest.raises(RoleContractPermissionRequired):
        await registry.activate(
            **{**args, "actor_id": other_actor},
            selection=(selection,),
            reason=ActivationReason.APPROVED_CONTRACT_REVIEW,
        )
    await registry.activate(
        **args, selection=(selection,), reason=ActivationReason.APPROVED_CONTRACT_REVIEW
    )
    assert set(await registry.load(**args)) == set(output)
    await registry.revoke(**args, reason=RevocationReason.PERMISSION_WITHDRAWN)
    assert (
        await db.execute(
            text("""
        SELECT activated_by, activate_reason, revoked_by, revoke_reason, revoked_at >= activated_at, manifest::text
        FROM public.project_role_contract_activations WHERE project_id = :p
    """),
            {"p": project},
        )
    ).one()[:5] == (actor, "approved_contract_review", actor, "permission_withdrawn", True)
    assert _SECRET not in (
        await db.scalar(text("SELECT manifest::text FROM public.project_role_contract_activations"))
    )
    with pytest.raises(RoleContractProvenanceUnavailable, match="contract_activation_unavailable"):
        await registry.load(**args)
    with pytest.raises(DBAPIError):
        async with db.begin_nested():
            await db.execute(
                text("DELETE FROM public.project_role_contract_activations WHERE project_id = :p"),
                {"p": project},
            )


@pytest.mark.parametrize(
    "fault",
    (
        "scope",
        "empty_selection",
        "duplicate_selection",
        "omit_clause",
        "changed_clause",
        "page_unknown",
        "source_partial",
    ),
)
async def test_activation_fails_closed_without_exact_inventory(
    db: AsyncSession, tmp_path: Path, fault: str
) -> None:
    tenant = uuid4()
    project = await _project(db, tenant)
    actor = await _user(db, tenant)
    await _grant(db, tenant, project, actor)
    selection, _ = await _pdf_source(db, tenant, project, tmp_path / "fixture.pdf")
    registry = RoleContractRegistry(db)
    project_target = project
    rows = (selection,)
    match = RoleContractProvenanceUnavailable
    if fault == "scope":
        project_target = await _project(db, tenant, new_tenant=False)
        match = RoleContractPermissionRequired
    elif fault == "empty_selection":
        rows = ()
    elif fault == "duplicate_selection":
        rows = (selection, selection)
    elif fault == "omit_clause":
        rows = (replace(selection, clause_ids=selection.clause_ids[1:]),)
    elif fault == "changed_clause":
        await db.execute(
            text("UPDATE public.clauses SET full_text = '<synthetic replacement>' WHERE id = :c"),
            {"c": selection.clause_ids[0]},
        )
    elif fault == "page_unknown":
        await db.execute(
            text("""
            UPDATE public.documents SET document_metadata = jsonb_set(document_metadata,
                ARRAY['parsed_text_page_spans_by_revision', CAST(:r AS uuid)::text, 'spans', '0', 'page_verified'], 'false'::jsonb)
            WHERE id = :d
        """),
            {"r": selection.revision_id, "d": selection.document_id},
        )
    else:
        await db.execute(
            text("DELETE FROM public.clauses WHERE id = :c"), {"c": selection.clause_ids[1]}
        )
    with pytest.raises(match):
        await registry.activate(
            tenant_id=tenant,
            project_id=project_target,
            actor_id=actor,
            selection=rows,
            reason=ActivationReason.APPROVED_CONTRACT_REVIEW,
        )
    assert (
        await db.scalar(
            text(
                "SELECT count(*) FROM public.project_role_contract_activations WHERE project_id = :p"
            ),
            {"p": project},
        )
        == 0
    )


async def test_changed_inventory_after_activation_cannot_be_read_or_reenabled_without_audit(
    db: AsyncSession, tmp_path: Path
) -> None:
    tenant = uuid4()
    project = await _project(db, tenant)
    actor = await _user(db, tenant)
    await _grant(db, tenant, project, actor)
    selection, _ = await _pdf_source(db, tenant, project, tmp_path / "fixture.pdf")
    registry = RoleContractRegistry(db)
    args = {"tenant_id": tenant, "project_id": project, "actor_id": actor}
    await registry.activate(
        **args, selection=(selection,), reason=ActivationReason.APPROVED_CONTRACT_REVIEW
    )
    # Modify existing test rows through a separate writer path. Exact pin is mandatory even
    # if the changed clause contains apparently valid wording and remains the same size.
    await db.execute(
        text("UPDATE public.clauses SET full_text = '<synthetic replacement>' WHERE id = :c"),
        {"c": selection.clause_ids[0]},
    )
    with pytest.raises(RoleContractProvenanceUnavailable, match="contract_inventory_unavailable"):
        await registry.load(**args)
    with pytest.raises(RoleContractProvenanceUnavailable, match="contract_activation_exists"):
        await registry.activate(
            **args, selection=(selection,), reason=ActivationReason.APPROVED_CONTRACT_REVIEW
        )
    await registry.revoke(**args, reason=RevocationReason.SOURCE_CHANGED)
    with pytest.raises(RoleContractProvenanceUnavailable, match="contract_inventory_unavailable"):
        await registry.activate(
            **args, selection=(selection,), reason=ActivationReason.APPROVED_CONTRACT_REVIEW
        )


@pytest.mark.parametrize("role, active", (("admin", False), ("viewer", True), ("api", True)))
async def test_project_assignment_requires_active_human_role(
    db: AsyncSession, role: str, active: bool
) -> None:
    tenant = uuid4()
    project = await _project(db, tenant)
    actor = await _user(db, tenant, role=role, active=active)
    await _grant(db, tenant, project, actor)
    with pytest.raises(RoleContractPermissionRequired):
        await RoleContractRegistry(db).load(tenant_id=tenant, project_id=project, actor_id=actor)


async def _committed_seed(
    engine: AsyncEngine, tmp_path: Path
) -> tuple[UUID, UUID, UUID, ContractRevisionSelection]:
    tenant = uuid4()
    async with AsyncSession(engine) as db, db.begin():
        project = await _project(db, tenant)
        actor = await _user(db, tenant)
        await _grant(db, tenant, project, actor)
        selection, _ = await _pdf_source(db, tenant, project, tmp_path / "fixture.pdf")
    return tenant, project, actor, selection


@pytest.mark.parametrize("revoke_first", (False, True))
async def test_use_and_revocation_serialize_in_both_orders(
    tmp_path: Path, revoke_first: bool
) -> None:
    assert _DSN
    engine = create_async_engine(
        _DSN.replace("postgresql://", "postgresql+asyncpg://", 1), hide_parameters=True
    )
    try:
        tenant, project, actor, selection = await _committed_seed(engine, tmp_path)
        args = {"tenant_id": tenant, "project_id": project, "actor_id": actor}
        async with AsyncSession(engine) as setup, setup.begin():
            await _scope(setup, tenant)
            await RoleContractRegistry(setup).activate(
                **args, selection=(selection,), reason=ActivationReason.APPROVED_CONTRACT_REVIEW
            )
        async with AsyncSession(engine) as first, AsyncSession(engine) as second:
            await _scope(first, tenant)
            await _scope(second, tenant)
            if revoke_first:
                await RoleContractRegistry(first).revoke(
                    **args, reason=RevocationReason.PERMISSION_WITHDRAWN
                )
                with pytest.raises(
                    RoleContractProvenanceUnavailable, match="contract_source_check_failed"
                ):
                    await RoleContractRegistry(second).load(**args)
            else:
                evidence = await RoleContractRegistry(first).load(**args)
                assert len(evidence) == 2
                with pytest.raises(
                    RoleContractProvenanceUnavailable, match="contract_revocation_failed"
                ):
                    await RoleContractRegistry(second).revoke(
                        **args, reason=RevocationReason.PERMISSION_WITHDRAWN
                    )
            await second.rollback()
            await first.commit()
            async with second.begin():
                await _scope(second, tenant)
                if not revoke_first:
                    await RoleContractRegistry(second).revoke(
                        **args, reason=RevocationReason.PERMISSION_WITHDRAWN
                    )
            async with first.begin():
                await _scope(first, tenant)
                with pytest.raises(
                    RoleContractProvenanceUnavailable, match="contract_activation_unavailable"
                ):
                    await RoleContractRegistry(first).load(**args)
    finally:
        await engine.dispose()


async def test_real_http_local_session_and_closed_output(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _DSN
    monkeypatch.setattr(settings, "database_url", _DSN)
    monkeypatch.setattr(settings, "db_echo", False)
    engine = create_async_engine(
        _DSN.replace("postgresql://", "postgresql+asyncpg://", 1), hide_parameters=True
    )
    await init_db()
    try:
        tenant, project, actor, selection = await _committed_seed(engine, tmp_path)
        async with AsyncSession(engine) as db, db.begin():
            await _scope(db, tenant)
            other_actor = await _user(db, tenant, role="admin")
        app = FastAPI()
        app.add_middleware(TenantIsolationMiddleware)
        app.include_router(role_contract_router, prefix="/api/v1")
        route = f"/api/v1/projects/{project}/contract-role-source"
        body = {
            "reason": "approved_contract_review",
            "revisions": [
                {
                    "document_id": str(selection.document_id),
                    "revision_id": str(selection.revision_id),
                    "clause_ids": list(map(str, selection.clause_ids)),
                }
            ],
        }

        def headers(user_id: UUID, role: UserRole) -> dict[str, str]:
            value = create_access_token(user_id, tenant, f"{user_id}@example.invalid", role)
            return {"Authorization": f"Bearer {value}"}

        session = headers(actor, UserRole.USER)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            assert (await client.get(route)).status_code == 401
            assert (
                await client.post(
                    route + "/activation", json=body, headers=headers(other_actor, UserRole.ADMIN)
                )
            ).status_code == 404
            assert (await client.get(route, headers=session)).status_code == 409
            invalid = await client.post(
                route + "/activation",
                json={**body, "actor": str(other_actor), "text": _SECRET},
                headers=session,
            )
            assert invalid.status_code == 422 and _SECRET not in invalid.text
            enabled = await client.post(route + "/activation", json=body, headers=session)
            assert enabled.status_code == 204 and not enabled.content
            real = await client.get(route, headers=session)
            assert real.status_code == 200 and real.headers["Cache-Control"] == "no-store"
            assert _SECRET not in real.text
            assert sorted(real.json(), key=lambda item: item["location"]["page"]) == [
                {
                    "label": "quality",
                    "location": {"clause_id": str(selection.clause_ids[0]), "page": 1},
                },
                {
                    "label": "operations_handover",
                    "location": {"clause_id": str(selection.clause_ids[2]), "page": 3},
                },
            ]
            stopped = await client.post(
                route + "/revocation", json={"reason": "permission_withdrawn"}, headers=session
            )
            assert stopped.status_code == 204 and not stopped.content
            assert (await client.get(route, headers=session)).status_code == 409
        captured = capsys.readouterr()
        assert _SECRET not in captured.out and _SECRET not in captured.err
    finally:
        await engine.dispose()
        await close_db()


async def test_rls_denies_cross_tenant_inventory_and_activation_on_runtime_role(
    tmp_path: Path,
) -> None:
    assert _DSN
    engine = create_async_engine(
        _DSN.replace("postgresql://", "postgresql+asyncpg://", 1), hide_parameters=True
    )
    try:
        tenant, project, actor, selection = await _committed_seed(engine, tmp_path)
        async with AsyncSession(engine) as db, db.begin():
            foreign = uuid4()
            await _project(db, foreign)
            await db.execute(
                text("CREATE ROLE c2pro_d5_runtime_check NOLOGIN NOSUPERUSER NOBYPASSRLS")
            )
            await db.execute(
                text("""
                GRANT SELECT, UPDATE ON public.projects, public.users, public.documents, public.document_revisions,
                    public.document_artifacts, public.clauses, public.project_role_contract_administrators
                    TO c2pro_d5_runtime_check
            """)
            )
            await db.execute(
                text("""
                GRANT SELECT, INSERT, UPDATE ON public.project_role_contract_activations TO c2pro_d5_runtime_check
            """)
            )
            await db.execute(text("SET LOCAL ROLE c2pro_d5_runtime_check"))
            assert (
                await db.scalar(
                    text(
                        "SELECT NOT rolbypassrls AND NOT rolsuper FROM pg_roles WHERE rolname = current_user"
                    )
                )
                is True
            )
            await _scope(db, tenant)
            args = {"tenant_id": tenant, "project_id": project, "actor_id": actor}
            await RoleContractRegistry(db).activate(
                **args, selection=(selection,), reason=ActivationReason.APPROVED_CONTRACT_REVIEW
            )
            assert len(await RoleContractRegistry(db).load(**args)) == 2
            own = await db.scalar(
                text("SELECT count(*) FROM public.project_role_contract_activations")
            )
            await _scope(db, foreign)
            assert own == 1
            assert (
                await db.scalar(
                    text("SELECT count(*) FROM public.project_role_contract_activations")
                )
                == 0
            )
            assert (
                await db.scalar(
                    text("SELECT count(*) FROM public.project_role_contract_administrators")
                )
                == 0
            )
            with pytest.raises(RoleContractPermissionRequired):
                await RoleContractRegistry(db).load(**args)
            with pytest.raises(RoleContractPermissionRequired):
                await RoleContractRegistry(db).load(**{**args, "tenant_id": foreign})
            # Test role/grants are fixture-only and are rolled back with the activation.
            await db.rollback()
    finally:
        await engine.dispose()
