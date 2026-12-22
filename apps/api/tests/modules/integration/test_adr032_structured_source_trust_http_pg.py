"""ADR-032 authenticated HTTP contract + real PostgreSQL readback.

The Clerk principal is test-injected (HTTP -> RLS -> DB path); this is not browser Clerk UAT.
"""
from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.analysis.adapters.http import structured_source_trust_router as routes
from src.analysis.adapters.persistence.models import DocumentArtifactORM
from src.core.auth.dependencies import get_current_user
from src.core.auth.models import Tenant, User, UserRole
from src.modules.hitl.adapters.persistence.project_review_grants import (
    ProjectReviewGrantRepository,
)
from src.modules.hitl.adapters.persistence.repository import SqlAlchemyReviewQueueRepository
from src.modules.hitl.application.project_review_authorization import ProjectCapability
from src.modules.hitl.domain.entities import ReviewStatus
from src.temporal.adapters.persistence.models import ProjectEventORM
from tests.modules.integration.grants_world import apply_grants_schema
from tests.modules.integration.test_adr032_structured_source_trust_pg import (
    EXCEPTION,
    _approver,
    _document,
    _Storage,
    _verifier,
    _world,
)

pytestmark = pytest.mark.asyncio


@pytest.mark.parametrize(
    ("mode", "expected_status"),
    [("off", 200), ("audit", 200), ("enforce", 403)],
)
async def test_http_structured_source_approval_requires_project_approve_capability_only_in_enforce(
    db: AsyncSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
    expected_status: int,
) -> None:
    """A visible reviewer without APPROVE_CANDIDATE cannot mutate a structured candidate in enforce mode.

    Removing the application-boundary ProjectReviewAuthorizer check must make the enforce case
    return 200 and promote the candidate, so this is a regression test for the authorization bug.
    """
    w, storage = await _world(db, tmp_path), _Storage()
    requester = await db.get(User, w["actor"])
    approver_id = await _approver(db, w)
    approver = await db.get(User, approver_id)
    assert requester is not None and approver is not None
    doc = await _document(db, w, tmp_path, storage)

    await apply_grants_schema(db)
    await db.execute(
        update(Tenant)
        .where(Tenant.id == w["tenant"])
        .values(settings={"hitl_project_authorization": {"mode": mode}})
    )
    if mode == "enforce":
        grantor = await db.scalar(
            select(User.id).where(
                User.tenant_id == w["tenant"],
                User.role == UserRole.ADMIN,
                User.id != approver.id,
            )
        )
        assert grantor is not None
        await ProjectReviewGrantRepository(db).grant(
            tenant_id=w["tenant"],
            project_id=w["project"],
            user_id=approver.id,
            capability=ProjectCapability.READ_REVIEW,
            granted_by=grantor,
            reason="The reviewer may see this candidate but may not approve it.",
        )
    await db.commit()

    monkeypatch.setattr(routes, "_verifier", lambda: _verifier(storage))
    app = FastAPI()
    app.include_router(routes.router, prefix="/api/v1")
    app.dependency_overrides[get_current_user] = lambda: requester
    request_url = f"/api/v1/documents/{doc['document']}/revisions/{doc['revision']}/trust-candidate"
    request_body = {"idempotency_key": f"http-project-auth-{mode}-request", "reason": "Please consider this source"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        created = await client.post(request_url, json=request_body)
        assert created.status_code == 201, created.text
        decision = {
            "review_row_id": created.json()["review_row_id"],
            "artifact_id": created.json()["artifact_id"],
            "artifact_version": created.json()["artifact_version"],
            "artifact_hash": created.json()["artifact_hash"],
            "decision": "APPROVE",
            "idempotency_key": f"http-project-auth-{mode}-decision",
            "reason": "Independent human approval",
        }
        app.dependency_overrides[get_current_user] = lambda: approver
        response = await client.post("/api/v1/structured-source-trust/decisions", json=decision)

    assert response.status_code == expected_status, response.text
    if mode != "enforce":
        assert response.json()["trust_state"] == "trusted"
        return

    assert response.json()["detail"]["code"] == "project_capability_required"
    artifact = await db.scalar(
        select(DocumentArtifactORM).where(
            DocumentArtifactORM.artifact_id == created.json()["artifact_id"]
        )
    )
    assert artifact is not None and artifact.trust_state == "proposed"
    review = await SqlAlchemyReviewQueueRepository(db, w["tenant"]).get_review_item_by_row_id(
        created.json()["review_row_id"]
    )
    assert review is not None and review.current_status is ReviewStatus.PENDING_REVIEW_REQUIRED
    assert "structured_trust_decision" not in review.metadata
    decided = await db.scalar(
        select(func.count())
        .select_from(ProjectEventORM)
        .where(
            ProjectEventORM.project_id == w["project"],
            ProjectEventORM.event_type == "structured_source.trust_decided",
        )
    )
    assert decided == 0


async def test_http_request_decide_and_error_mapping(
    db: AsyncSession, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    w, storage = await _world(db, tmp_path), _Storage()
    approver_id = await _approver(db, w)
    requester = await db.get(User, w["actor"])
    approver = await db.get(User, approver_id)
    assert requester is not None and approver is not None
    doc = await _document(db, w, tmp_path, storage)
    monkeypatch.setattr(routes, "_verifier", lambda: _verifier(storage))

    app = FastAPI()
    app.include_router(routes.router, prefix="/api/v1")
    app.dependency_overrides[get_current_user] = lambda: requester
    url = f"/api/v1/documents/{doc['document']}/revisions/{doc['revision']}/trust-candidate"
    body = {"idempotency_key": "http-adr032-request", "reason": "Please consider this source"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        created = await client.post(url, json=body)
        assert created.status_code == 201, created.text
        data = created.json()
        assert data["trust_state"] == "proposed" and data["replayed"] is False
        assert data["source_assessment"] == "NOT_ASSESSED" and data["family"] == "budget"
        replay = await client.post(url, json=body)
        assert replay.status_code == 201 and replay.json()["replayed"] is True
        assert replay.json()["artifact_id"] == data["artifact_id"]
        # Foreign / unknown revision and non-current revision are mapped, never a 500.
        missing = await client.post(
            f"/api/v1/documents/{doc['document']}/revisions/{uuid4()}/trust-candidate", json=body
        )
        assert missing.status_code == 404 and missing.json()["detail"]["code"] == "not_found"
        # Client cannot smuggle actor/tenant fields.
        smuggled = await client.post(url, json={**body, "actor_user_id": str(uuid4())})
        assert smuggled.status_code == 422

    decision = {
        "review_row_id": data["review_row_id"], "artifact_id": data["artifact_id"],
        "artifact_version": data["artifact_version"], "artifact_hash": data["artifact_hash"],
        "decision": "APPROVE", "idempotency_key": "http-adr032-decide", "reason": "Exact source approved",
    }
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Self-approval without the audited exception -> 403 with the separation reason.
        own = await client.post("/api/v1/structured-source-trust/decisions", json=decision)
        assert own.status_code == 403 and own.json()["detail"]["code"] == "SEPARATION_OF_DUTIES_REQUIRED"
        app.dependency_overrides[get_current_user] = lambda: approver
        stale = await client.post(
            "/api/v1/structured-source-trust/decisions", json={**decision, "artifact_version": 99}
        )
        assert stale.status_code == 409 and stale.json()["detail"]["code"] == "stale_candidate"
        ok = await client.post("/api/v1/structured-source-trust/decisions", json=decision)
        assert ok.status_code == 200, ok.text
        assert ok.json()["trust_state"] == "trusted" and ok.json()["self_approved"] is False
        assert ok.json()["independent"] is True
        assert ok.json()["authority"] == "EXPLICIT_HUMAN_STRUCTURED_SOURCE_TRUST"
        again = await client.post("/api/v1/structured-source-trust/decisions", json=decision)
        assert again.status_code == 200 and again.json()["replayed"] is True
        conflicting = await client.post(
            "/api/v1/structured-source-trust/decisions",
            json={**decision, "decision": "REJECT", "idempotency_key": "http-adr032-other"},
        )
        assert conflicting.status_code == 409 and conflicting.json()["detail"]["code"] == "already_decided"

    stranger = User(
        id=uuid4(), tenant_id=uuid4(), email=f"adr032-{uuid4().hex}@example.invalid",
        clerk_user_id=f"adr032-{uuid4().hex}", is_active=True, is_verified=False,
    )
    app.dependency_overrides[get_current_user] = lambda: stranger
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        denied = await client.post(url, json=body)
        assert denied.status_code == 404
        denied_decision = await client.post("/api/v1/structured-source-trust/decisions", json=decision)
        assert denied_decision.status_code == 404


async def test_http_self_approval_exception_is_honoured_and_recorded(
    db: AsyncSession, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    w, storage = await _world(db, tmp_path), _Storage()
    requester = await db.get(User, w["actor"])
    assert requester is not None
    doc = await _document(db, w, tmp_path, storage)
    await db.execute(
        update(Tenant).where(Tenant.id == w["tenant"]).values(
            settings={
                "hitl_project_authorization": {"mode": "off"},
                "trust_governance": {"structured_source_self_approval": EXCEPTION},
            }
        )
    )
    await db.commit()
    monkeypatch.setattr(routes, "_verifier", lambda: _verifier(storage))
    app = FastAPI()
    app.include_router(routes.router, prefix="/api/v1")
    app.dependency_overrides[get_current_user] = lambda: requester
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        created = (await client.post(
            f"/api/v1/documents/{doc['document']}/revisions/{doc['revision']}/trust-candidate",
            json={"idempotency_key": "http-adr032-self-req", "reason": "Single-human tenant"},
        )).json()
        out = await client.post("/api/v1/structured-source-trust/decisions", json={
            "review_row_id": created["review_row_id"], "artifact_id": created["artifact_id"],
            "artifact_version": created["artifact_version"], "artifact_hash": created["artifact_hash"],
            "decision": "APPROVE", "idempotency_key": "http-adr032-self-dec", "reason": "Self approval, audited",
        })
    assert out.status_code == 200 and out.json()["self_approved"] is True
    assert out.json()["independent"] is False
    assert (await db.scalar(select(Tenant.settings).where(Tenant.id == w["tenant"])))["trust_governance"]


async def test_legacy_hitl_routes_answer_409_and_expose_the_exact_candidate(
    db: AsyncSession, test_session_factory, tmp_path: Path
) -> None:
    """The legacy approve/reject routes refuse a bound thread-less review (409, review untouched);
    the queue response carries the exact binding the reviewer must decide."""
    from types import SimpleNamespace

    from fastapi import HTTPException

    from src.analysis.application.structured_source_trust import RequestStructuredSourceTrustService
    from src.modules.hitl.adapters.http import router as hitl_router
    from src.modules.hitl.adapters.http.schemas import ApproveRequest, RejectRequest
    from src.modules.hitl.adapters.notifications.log_notification_service import (
        LogNotificationService,
    )
    from src.modules.hitl.adapters.persistence.repository import SqlAlchemyReviewQueueRepository
    from src.modules.hitl.application.human_in_the_loop_service import HumanInTheLoopService
    from src.modules.hitl.domain.entities import ReviewStatus
    from src.modules.hitl.domain.services import ConfidenceRouter

    w, storage = await _world(db, tmp_path), _Storage()
    doc = await _document(db, w, tmp_path, storage)
    async with test_session_factory() as session:
        receipt = await RequestStructuredSourceTrustService(session, _verifier(storage)).execute(
            tenant_id=w["tenant"], document_id=doc["document"], revision_id=doc["revision"],
            actor_user_id=w["actor"], idempotency_key="http-adr032-legacy", reason="legacy guard",
        )
        await session.commit()

    async with test_session_factory() as session:
        service = HumanInTheLoopService(
            review_queue_repo=SqlAlchemyReviewQueueRepository(session=session, tenant_id=w["tenant"]),
            notification_service=LogNotificationService(),
            confidence_router=ConfidenceRouter(),
        )
        user = SimpleNamespace(
            id=w["actor"], tenant_id=w["tenant"], role=UserRole.USER, is_active=True, full_name="Legacy Route User"
        )
        with pytest.raises(HTTPException) as approve:
            await hitl_router.approve_item(
                doc["document"], ApproveRequest(row_id=receipt.review_row_id), w["tenant"], user,
                service, None,  # type: ignore[arg-type]
            )
        assert approve.value.status_code == 409
        assert "structured-source-trust/decisions" in str(approve.value.detail)
        with pytest.raises(HTTPException) as reject:
            await hitl_router.reject_item(
                doc["document"], RejectRequest(reason="no", row_id=receipt.review_row_id), w["tenant"],
                user, service, None,  # type: ignore[arg-type]
            )
        assert reject.value.status_code == 409
        review = await service.review_queue_repo.get_review_item_by_row_id(receipt.review_row_id)  # type: ignore[attr-defined]
        assert review is not None and review.current_status is ReviewStatus.PENDING_REVIEW_REQUIRED
        response = hitl_router._to_review_item_response(review)
        assert response.trust_kind == "structured_source" and response.resumable is False
        assert response.candidate_binding is not None
        assert response.candidate_binding["artifact_hash"] == receipt.artifact_hash
        assert response.decision_ready is True


async def test_http_read_only_user_cannot_request_structured_source_validation(
    db: AsyncSession, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    w, storage = await _world(db, tmp_path), _Storage()
    doc = await _document(db, w, tmp_path, storage)
    await db.execute(update(User).where(User.id == w["actor"]).values(role=UserRole.VIEWER))
    await db.commit()
    viewer = await db.get(User, w["actor"])
    assert viewer is not None and viewer.role == UserRole.VIEWER

    monkeypatch.setattr(routes, "_verifier", lambda: _verifier(storage))
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[get_current_user] = lambda: viewer
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            f"/documents/{doc['document']}/revisions/{doc['revision']}/trust-candidate",
            json={"idempotency_key": "http-read-only-request", "reason": "Synthetic validation request"},
        )
    assert response.status_code == 403, response.text
    assert await db.scalar(
        select(func.count()).select_from(DocumentArtifactORM).where(
            DocumentArtifactORM.document_id == doc["document"],
        )
    ) == 0
    assert await db.scalar(
        select(func.count()).select_from(ProjectEventORM).where(
            ProjectEventORM.project_id == w["project"],
            ProjectEventORM.event_type == "structured_source.trust_requested",
        )
    ) == 0


async def test_health_use_receipt_is_exact_scoped_and_only_visible_after_approval(
    db: AsyncSession, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Use an amount-only workbook without weakening generic ADR-032 approval."""
    import hashlib
    from datetime import UTC, datetime, timedelta
    from io import BytesIO

    from openpyxl import Workbook

    from src.documents.adapters.persistence.models import DocumentORM
    from src.documents.domain.models import DocumentType
    from src.health.adapters.b10_source_receipts import read_health_source_receipts

    w, storage = await _world(db, tmp_path), _Storage()
    approver_id = await _approver(db, w)
    requester, approver = await db.get(User, w["actor"]), await db.get(User, approver_id)
    assert requester is not None and approver is not None
    await db.execute(update(DocumentORM).where(DocumentORM.id == w["document"]).values(document_type=DocumentType.CONTRACT))
    book = Workbook()
    book.active.append(["Código", "Descripción", "Moneda", "Importe"])
    book.active.append(["001", "Obra", "EUR", 240])
    stream = BytesIO()
    book.save(stream)
    book.close()
    data_bytes = stream.getvalue()
    doc = await _document(db, w, tmp_path, storage, source_bytes=data_bytes)
    sha = hashlib.sha256(data_bytes).hexdigest()

    monkeypatch.setattr(routes, "_verifier", lambda: _verifier(storage))
    app = FastAPI()
    app.include_router(routes.router, prefix="/api/v1")
    app.dependency_overrides[get_current_user] = lambda: requester
    url = f"/api/v1/documents/{doc['document']}/revisions/{doc['revision']}/trust-candidate"
    decide_url = "/api/v1/structured-source-trust/decisions"
    start = datetime.now(UTC)
    use = {"role": "budget_contracted", "contract_revision_id": str(w["revision"]), "scope_key": "scope-A", "tax_basis": "net"}
    body = {"idempotency_key": "health-amount-only-request", "reason": "Review the exact Health use"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.post(url, json=body)).status_code == 422
        assert (await client.post(url, json={**body, "health_use": {**use, "contract_revision_id": str(uuid4())}})).status_code == 422
        proposed = await client.post(url, json={**body, "health_use": use})
        assert proposed.status_code == 201, proposed.text
        data = proposed.json()
        assert data["source_assessment"] == "HEALTH_USE_PROPOSED" and data["health_use"] == use
        assert data["row_count"] == 1
        assert not await read_health_source_receipts(db, w["tenant"], w["project"], datetime.now(UTC))
        decision = {k: data[k] for k in ("review_row_id", "artifact_id", "artifact_version", "artifact_hash")}
        decision.update(decision="APPROVE", idempotency_key="health-amount-only-approval", reason="Approved the exact award use")
        own = await client.post(decide_url, json=decision)
        assert own.status_code == 403 and own.json()["detail"]["code"] == "SEPARATION_OF_DUTIES_REQUIRED"
        app.dependency_overrides[get_current_user] = lambda: approver
        accepted = await client.post(decide_url, json=decision)
        assert accepted.status_code == 200, accepted.text
        assert accepted.json()["source_assessment"] == "HEALTH_USE_APPROVED" and accepted.json()["health_use"] == use
    await db.rollback()
    now = datetime.now(UTC)
    assert not await read_health_source_receipts(db, w["tenant"], w["project"], start - timedelta(seconds=1))
    assert not await read_health_source_receipts(db, uuid4(), w["project"], now)
    (receipt,) = await read_health_source_receipts(db, w["tenant"], w["project"], now)
    assert receipt.evidence.revision_id == doc["revision"]
    assert receipt.source.blob_sha256 == sha and receipt.source.health_budget_rows[0].item_code == "001"
    assert receipt.source.health_budget_rows[0].amount == 240
