"""WP14 creator defaults on actual PostgreSQL, through actual HTTP routers."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from importlib import util
from pathlib import Path
from runpy import run_path
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from src.analysis.adapters.persistence.models import DocumentArtifactORM
from src.analysis.domain.trust import CandidateBinding, artifact_digest
from src.core.auth.dependencies import get_current_user
from src.core.auth.models import User, UserRole
from src.documents.adapters.persistence.models import DocumentORM, DocumentProcessingOperationORM
from src.modules.hitl.adapters.http import finding_decision_router as findings
from src.modules.hitl.adapters.persistence.models import ReviewItemORM
from src.modules.hitl.adapters.persistence.project_review_grants import ProjectReviewGrantRepository
from src.modules.hitl.application.project_review_authorization import ProjectCapability
from src.modules.hitl.domain.entities import ReviewStatus
from src.projects.adapters.http import router as projects
from src.temporal.adapters.persistence.models import DocumentRevisionORM
from tests.modules.integration.grants_world import build_world, in_tenant
from tests.modules.integration.test_p0b_crash_safe_resume_recovery import (
    independent_sessions,  # noqa: F401
)

pytestmark = pytest.mark.asyncio


def b2_migration():
    filename = Path(__file__).resolve().parents[3] / "alembic/versions/20261208_0001_b2_creator_review_grants.py"
    spec = util.spec_from_file_location("b2_creator_migration", filename)
    assert spec is not None and spec.loader is not None
    module = util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def apply_b2(db):
    connection = await db.connection()
    for statement in b2_migration().UPGRADE_STATEMENTS:
        await connection.exec_driver_sql(statement)
    await db.commit()


async def test_creator_receives_only_own_project_permissions_and_revocation_works(
    db, independent_sessions, monkeypatch,
):
    w = await build_world(db)
    await apply_b2(db)
    # This ledger is migration-owned; the metadata fixture does not install
    # it for a new suite automatically. Use the existing exact DDL.
    if (await db.execute(text("SELECT to_regclass('public.hitl_finding_decisions')"))).scalar_one_or_none() is None:
        ledger = Path(__file__).resolve().parents[3] / "alembic/versions/20261008_0001_hitl_finding_decisions.py"
        for statement in run_path(str(ledger))["UPGRADE_STATEMENTS"]:
            await (await db.connection()).exec_driver_sql(statement)
        await db.commit()
    creator = await db.get(User, w.reviewer_a)
    outsider = await db.get(User, w.outsider_a)
    assert creator is not None and outsider is not None
    monkeypatch.setattr(projects, "get_session_with_tenant", independent_sessions)
    app = FastAPI()
    app.include_router(projects.router)
    app.include_router(findings.router)
    actor = creator

    async def session_dependency():
        async with independent_sessions(actor.tenant_id) as session:
            yield session

    app.dependency_overrides[get_current_user] = lambda: actor
    app.dependency_overrides[findings.get_finding_session] = session_dependency
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post("/projects", json={"name": "Synthetic B2 project"})
        assert response.status_code == 201
        project_id = UUID(response.json()["id"])
        grants = await ProjectReviewGrantRepository(db).list_active(tenant_id=w.tenant_a, project_id=project_id)
        assert {g.capability for g in grants} == set(ProjectCapability)
        assert all(g.user_id == creator.id and g.actor == "system:project-creator"
                   and g.granted_by is None and g.reason == "creator_default"
                   and not g.self_grant_exception for g in grants)
        await in_tenant(db, w.tenant_a)
        events = (await db.execute(text(
            "SELECT actor, payload FROM project_events WHERE project_id = :p "
            "AND event_type = 'hitl.project_grant_created'"
        ), {"p": project_id})).all()
        assert len(events) == 3 and all(actor == "system:project-creator" for actor, _ in events)
        assert {payload["permission"] for _, payload in events} == {c.value for c in ProjectCapability}
        assert all(payload["reason"] == "creator_default" for _, payload in events)
        assert await ProjectReviewGrantRepository(db).list_active(tenant_id=w.tenant_a, project_id=w.p1) == []
        assert await ProjectReviewGrantRepository(db).list_active(tenant_id=w.tenant_b, project_id=w.p_b) == []
        # A real candidate-bound GET, not just an advisory capabilities call.
        # All rows are synthetic and use the exact project created above.
        deleted = await client.delete(f"/projects/{project_id}")
        assert deleted.status_code == 409
        assert (await client.get(f"/projects/{project_id}")).status_code == 200
        document_id, revision_id, artifact_id = uuid4(), uuid4(), uuid4()
        db.add(DocumentORM(
            id=document_id, tenant_id=w.tenant_a, project_id=project_id,
            document_type="contract", filename="synthetic-b2.pdf",
            upload_status="parsed_pending_analysis",
        ))
        await db.flush()
        db.add(DocumentRevisionORM(
            revision_id=revision_id, document_id=document_id, project_id=project_id,
            tenant_id=w.tenant_a, rev_no=1, blob_hash="a" * 64,
            blob_key=f"synthetic-b2/{document_id}",
        ))
        await db.flush()
        db.add(DocumentProcessingOperationORM(
            document_id=document_id, tenant_id=w.tenant_a, revision_id=revision_id,
            generation=1, stage="ANALYSIS", phase="RUNNING", attempt_id=uuid4(),
            owner_token=uuid4(), fencing_token=1,
            lease_expires_at=datetime.now(UTC).replace(tzinfo=None) + timedelta(hours=1),
        ))
        payload = {"extracted_risks": [{"title": "Synthetic finding", "severity": "HIGH"}]}
        binding = CandidateBinding(artifact_id, document_id, 1, artifact_digest(payload))
        db.add(DocumentArtifactORM(
            artifact_id=artifact_id, document_id=document_id, document_revision_id=revision_id,
            tenant_id=w.tenant_a, project_id=project_id, payload=payload,
            artifact_hash=binding.artifact_hash, artifact_version=1,
            trust_state="proposed", lifecycle_status="active",
        ))
        await db.flush()
        review = ReviewItemORM(
            id=uuid4(), item_id=document_id, item_type="contract", tenant_id=w.tenant_a,
            project_id=project_id, document_id=document_id,
            current_status=ReviewStatus.PENDING_REVIEW_REQUIRED,
            thread_id=f"synthetic-b2-{document_id}", checkpoint_id="synthetic-checkpoint",
            lineage_generation=1, lineage_fencing_token=1,
            review_metadata={"trust_candidate_required": True, "candidate_binding": binding.as_json()},
            sla_due_date=datetime.now(UTC).replace(tzinfo=None) + timedelta(days=1),
        )
        other_review = ReviewItemORM(
            id=uuid4(), item_id=w.p1, item_type="contract", tenant_id=w.tenant_a,
            project_id=w.p1, current_status=ReviewStatus.PENDING_REVIEW_REQUIRED,
            sla_due_date=datetime.now(UTC).replace(tzinfo=None) + timedelta(days=1),
        )
        db.add_all([review, other_review])
        await db.commit()
        path = f"/hitl/reviews/{review.id}/capabilities"
        response = await client.get(path)
        assert response.status_code == 200
        assert all(response.json()[key] for key in ("read_review", "review_finding", "approve_candidate"))
        findings_path = f"/hitl/reviews/{review.id}/findings"
        response = await client.get(findings_path)
        assert response.status_code == 200, response.text
        assert response.json()["findings"][0]["risk"]["title"] == "Synthetic finding"
        assert (await client.get(f"/hitl/reviews/{other_review.id}/capabilities")).status_code == 404
        assert (await client.get(f"/hitl/reviews/{other_review.id}/findings")).status_code == 404
        actor = outsider
        assert (await client.get(path)).status_code == 404
        assert (await client.get(findings_path)).status_code == 404
        actor = creator
        grant = next(g for g in grants if g.capability == ProjectCapability.APPROVE_CANDIDATE)
        await ProjectReviewGrantRepository(db).revoke(
            tenant_id=w.tenant_a, grant_id=grant.grant_id, revoked_by=w.admin_a, reason="Synthetic revocation",
        )
        await db.commit()
        response = await client.get(path)
        assert response.status_code == 200
        assert response.json()["approve_candidate"] is False
        assert response.json()["read_review"] is True
        read_grant = next(g for g in grants if g.capability == ProjectCapability.READ_REVIEW)
        await ProjectReviewGrantRepository(db).revoke(
            tenant_id=w.tenant_a, grant_id=read_grant.grant_id, revoked_by=w.admin_a,
            reason="Synthetic read revocation",
        )
        await db.commit()
        assert (await client.get(findings_path)).status_code == 403
        assert creator.role == UserRole.USER


async def _backfill(db, tenant, project, creator, *, evidence="synthetic:verified-creator"):
    return (await db.execute(text(
        "SELECT public.project_review_creator_backfill(:t, :p, :u, :a, :e)"
    ), {"t": tenant, "p": project, "u": creator,
        "a": "https://github.com/AI-Gen-AI/C2Pro/issues/1342#issuecomment-1",
        "e": evidence})).scalar_one()


async def test_backfill_is_explicit_idempotent_and_never_resurrects_a_revocation(db):
    w = await build_world(db)
    await apply_b2(db)
    repo = ProjectReviewGrantRepository(db)
    old = await repo.grant(tenant_id=w.tenant_a, project_id=w.p1, user_id=w.reviewer_a,
                           capability=ProjectCapability.READ_REVIEW, granted_by=w.admin_a,
                           reason="Synthetic historical manual grant")
    await repo.revoke(tenant_id=w.tenant_a, grant_id=old, revoked_by=w.admin_a,
                      reason="Synthetic historical revocation")
    await db.commit()
    await in_tenant(db, w.tenant_a)
    assert await _backfill(db, w.tenant_a, w.p1, w.reviewer_a) == 2
    await db.commit()
    await in_tenant(db, w.tenant_a)
    assert await _backfill(db, w.tenant_a, w.p1, w.reviewer_a) == 0
    grants = await repo.list_active(tenant_id=w.tenant_a, project_id=w.p1)
    assert {g.capability for g in grants} == {
        ProjectCapability.REVIEW_FINDING, ProjectCapability.APPROVE_CANDIDATE,
    }
    assert all(g.actor == "system:project-creator" for g in grants)
    receipt = (await db.execute(text(
        "SELECT creator_user_id, source, approval_reference, evidence_reference "
        "FROM project_review_creator_receipts WHERE project_id = :p"
    ), {"p": w.p1})).one()
    assert tuple(receipt) == (w.reviewer_a, "authorized_backfill",
        "https://github.com/AI-Gen-AI/C2Pro/issues/1342#issuecomment-1", "synthetic:verified-creator")
    count = (await db.execute(text("SELECT count(*) FROM project_review_grants WHERE project_id = :p"),
                              {"p": w.p1})).scalar_one()
    assert count == 3  # original revoked READ + exactly two new grants
    assert (await db.execute(text(
        "SELECT revoked_at IS NOT NULL FROM project_review_grants WHERE grant_id = :g"
    ), {"g": old})).scalar_one()
    await db.commit()
    for tenant, project, creator, evidence, message in (
        (w.tenant_a, w.p1, w.outsider_a, "synthetic:other", "cannot be reassigned"),
        (w.tenant_a, w.p2, w.user_b, "synthetic:foreign", "active human"),
        (w.tenant_b, w.p_b, w.user_b, "synthetic:foreign", "explicit tenant"),
        (w.tenant_a, w.p2, w.reviewer_a, "", "approved creator evidence"),
    ):
        await in_tenant(db, w.tenant_a)
        with pytest.raises(DBAPIError, match=message):
            await _backfill(db, tenant, project, creator, evidence=evidence)
        await db.rollback()


async def test_service_and_viewer_accounts_do_not_get_creator_defaults_or_forge_identity(db, independent_sessions, monkeypatch):
    w = await build_world(db)
    await apply_b2(db)
    human = await db.get(User, w.reviewer_a)
    assert human is not None
    users = [User(
        id=uuid4(), tenant_id=w.tenant_a, email=f"b2-{role.value}-{uuid4().hex}@example.invalid",
        role=role, is_active=True, is_verified=True,
    ) for role in (UserRole.API, UserRole.VIEWER)]
    db.add_all(users)
    await db.commit()
    monkeypatch.setattr(projects, "get_session_with_tenant", independent_sessions)
    app = FastAPI()
    app.include_router(projects.router)
    actor = human
    app.dependency_overrides[get_current_user] = lambda: actor
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        for actor in [human, *users]:
            response = await client.post("/projects", json={
                "name": f"Synthetic {actor.role.value}",
                "review_creator_user_id": str(w.admin_a),
                "metadata": {"review_creator_user_id": str(w.admin_a)},
                "tenant_id": str(w.tenant_b),
            })
            assert response.status_code == 201
            assert response.json()["tenant_id"] == str(w.tenant_a)
            project_id = UUID(response.json()["id"])
            grants = await ProjectReviewGrantRepository(db).list_active(
                tenant_id=w.tenant_a, project_id=project_id,
            )
            if actor is human:
                assert len(grants) == 3
                assert {g.user_id for g in grants} == {human.id}
            else:
                assert grants == []
                assert (await db.execute(text(
                    "SELECT count(*) FROM project_review_creator_receipts WHERE project_id = :p"
                ), {"p": project_id})).scalar_one() == 0
    # Import/copy can carry arbitrary metadata, but never the authenticated
    # transaction pin for a newly generated project UUID.
    imported = uuid4()
    await db.execute(text("""
        INSERT INTO projects(id,tenant_id,name,project_type,status,currency,created_at,updated_at,metadata)
        VALUES (:p,:t,'Synthetic imported project','construction','draft','EUR',now(),now(),
                jsonb_build_object('review_creator_user_id',cast(:u as text)))
    """), {"p": imported, "t": w.tenant_a, "u": str(human.id)})
    await db.commit()
    assert await ProjectReviewGrantRepository(db).list_active(
        tenant_id=w.tenant_a, project_id=imported,
    ) == []



async def test_project_creation_rolls_back_if_one_grant_audit_event_fails(db, independent_sessions, monkeypatch):
    w = await build_world(db)
    await apply_b2(db)
    creator = await db.get(User, w.reviewer_a)
    assert creator is not None
    await db.execute(text("""
        CREATE FUNCTION public.b2_test_refuse_event() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.actor = 'system:project-creator' AND NEW.payload->>'permission' = 'REVIEW_FINDING' THEN
                RAISE EXCEPTION 'synthetic audit failure';
            END IF;
            RETURN NEW;
        END $$;
    """))
    await db.execute(text("""
        CREATE TRIGGER b2_test_refuse_event BEFORE INSERT ON public.project_events
        FOR EACH ROW EXECUTE FUNCTION public.b2_test_refuse_event()
    """))
    await db.commit()
    monkeypatch.setattr(projects, "get_session_with_tenant", independent_sessions)
    app = FastAPI()
    app.include_router(projects.router)
    app.dependency_overrides[get_current_user] = lambda: creator
    async with AsyncClient(transport=ASGITransport(app=app, raise_app_exceptions=False),
                           base_url="http://test") as client:
        response = await client.post("/projects", json={"name": "Synthetic rollback project"})
        assert response.status_code == 500
    async with independent_sessions(w.tenant_a) as session:
        assert (await session.execute(text(
            "SELECT count(*) FROM projects WHERE tenant_id=:t AND name='Synthetic rollback project'"
        ), {"t": w.tenant_a})).scalar_one() == 0
        for table in ("project_review_creator_receipts", "project_review_grants", "project_events"):
            assert (await session.execute(text(
                f"SELECT count(*) FROM {table} WHERE tenant_id=:t"
            ), {"t": w.tenant_a})).scalar_one() == 0


async def test_b2_rejects_direct_creator_grants_receipt_mutation_and_preserves_rls(db):
    w = await build_world(db)
    await apply_b2(db)
    await in_tenant(db, w.tenant_a)
    assert await _backfill(db, w.tenant_a, w.p1, w.reviewer_a) == 3
    await db.commit()
    await in_tenant(db, w.tenant_a)
    await db.execute(text("SELECT set_config('app.project_review_grants_writer', 'creator', true)"))
    with pytest.raises(DBAPIError, match="governed functions"):
        await db.execute(text("""
            INSERT INTO project_review_grants
              (grant_id,tenant_id,project_id,user_id,permission,grant_reason,grant_origin)
            VALUES (gen_random_uuid(),:t,:p,:u,'READ_REVIEW','creator_default','creator_default')
        """), {"t": w.tenant_a, "p": w.p2, "u": w.reviewer_a})
    await db.rollback()
    await in_tenant(db, w.tenant_a)
    with pytest.raises(DBAPIError, match="append-only"):
        await db.execute(text("DELETE FROM project_review_creator_receipts WHERE project_id=:p"), {"p": w.p1})
    await db.rollback()

    # Real unprivileged database role: read policy isolates receipts and grants,
    # and the operator-only function and direct writes are not executable.
    role = f"b2_reader_{uuid4().hex[:10]}"
    await db.execute(text(f"CREATE ROLE {role} NOLOGIN NOSUPERUSER NOBYPASSRLS"))
    await db.execute(text(f"GRANT USAGE ON SCHEMA public TO {role}"))
    await db.execute(text(f"GRANT SELECT ON project_review_creator_receipts, project_review_grants TO {role}"))
    await db.commit()
    try:
        for tenant, expected in ((w.tenant_a, (1, 3)), (w.tenant_b, (0, 0)), (None, (0, 0))):
            await db.execute(text(f"SET LOCAL ROLE {role}"))
            await in_tenant(db, tenant)
            actual = tuple((await db.execute(text(
                "SELECT (SELECT count(*) FROM project_review_creator_receipts), "
                "(SELECT count(*) FROM project_review_grants)"
            ))).one())
            assert actual == expected
            await db.rollback()
        await db.execute(text(f"SET LOCAL ROLE {role}"))
        await in_tenant(db, w.tenant_a)
        with pytest.raises(DBAPIError, match="permission denied"):
            await _backfill(db, w.tenant_a, w.p2, w.reviewer_a)
        await db.rollback()
    finally:
        await db.execute(text("RESET ROLE"))
        await db.execute(text(f"DROP OWNED BY {role}"))
        await db.execute(text(f"DROP ROLE IF EXISTS {role}"))
        await db.commit()
