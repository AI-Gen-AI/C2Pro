"""ADR-037 first proposal: real HTTP, draft persistence and authority checks on PostgreSQL."""

from collections.abc import AsyncIterator
from datetime import UTC, date, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.analysis.domain.contracts import StructuredSource
from src.core.auth.dependencies import get_current_user
from src.core.auth.models import UserRole
from src.core.handlers import register_exception_handlers
from src.health.adapters.b10_source_receipts import UseReceipt
from src.health.domain.b10 import RevisionEvidence
from src.health.domain.source_approval import (
    ApprovedBudgetRow,
    ApprovedScheduleRow,
    ContractedBudgetUse,
    MilestoneLink,
    ScheduleBaselineUse,
)
from src.projects.adapters.persistence.models import ProjectORM
from src.wbs.adapters.http.proposal_router import get_proposal_service, router
from src.wbs.adapters.persistence.governance_models import (
    WBSBaselineORM,
    WBSChangeSetNodeORM,
    WBSChangeSetORM,
)
from src.wbs.adapters.persistence.models import WBSNodeORM
from src.wbs.proposals.service import InitialProposalService
from tests.modules.integration.test_pc2a1_wbs_governance_foundation import _scope, _user

pytestmark = pytest.mark.asyncio


def _fixture(label: str) -> tuple[UseReceipt, UseReceipt, RevisionEvidence]:
    now = datetime.now(UTC)
    def evidence() -> RevisionEvidence:
        return RevisionEvidence(revision_id=uuid4(), locator="Aprobación", observed_at=now)
    contract = evidence()
    schedule_evidence, budget_evidence = evidence(), evidence()
    base = {"blob_sha256": "a" * 64, "parser_id": "synthetic", "parser_version": "1",
            "row_count": 1, "content_digest": "b" * 64}
    return (
        UseReceipt(uuid4(), schedule_evidence, StructuredSource(
            family="schedule", **base,
            health_use=ScheduleBaselineUse(role="schedule_baseline", contract_document_id=uuid4(),
                milestones=(MilestoneLink(key=label, clause_code="3.1", quote_contains="hito sintético", completion=True),)),
            health_schedule_rows=(ApprovedScheduleRow(key=label, date=date(2027, 1, 5), locator="Cronograma!2", basis="reference"),),
        )),
        UseReceipt(uuid4(), budget_evidence, StructuredSource(
            family="budget", **base,
            health_use=ContractedBudgetUse(role="budget_contracted", contract_revision_id=contract.revision_id,
                                           scope_key="base", tax_basis="net"),
            health_budget_rows=(ApprovedBudgetRow(item_code="100", description=label, amount=100,
                                                  currency="EUR", locator="Presupuesto!2"),),
        )),
        contract,
    )


@pytest.mark.parametrize(("profile", "label", "group"), [
    ("epc", "Montaje de estructura", "Obra y montaje"),
    ("software", "Integración de datos", "Datos e integraciones"),
])
async def test_http_preview_and_explicit_draft(db: AsyncSession, monkeypatch, profile: str, label: str, group: str) -> None:
    s = await _scope(db)
    other = await _scope(db)
    api = await _user(db, s.tenant, UserRole.API)
    schedule, budget, contract = _fixture(label)
    receipts = [schedule]
    principal = SimpleNamespace(tenant_id=s.tenant, id=s.author.user_id, role=s.author.role)

    async def read_receipts(_db, tenant, project, _cutoff):
        assert (tenant, project) == (s.tenant, s.project)
        return tuple(receipts)

    async def read_contract(_db, tenant, project, revision, _cutoff):
        assert (tenant, project, revision) == (s.tenant, s.project, contract.revision_id)
        return contract

    monkeypatch.setattr("src.wbs.proposals.service.read_health_source_receipts", read_receipts)
    monkeypatch.setattr("src.wbs.proposals.service.contract_receipt", read_contract)
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(router)

    async def service() -> AsyncIterator[InitialProposalService]:
        yield InitialProposalService(db)

    app.dependency_overrides[get_proposal_service] = service
    app.dependency_overrides[get_current_user] = lambda: principal
    root = f"/projects/{s.project}/wbs-proposals"
    body = {"provider": "deterministic", "profile": profile}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        assert (await client.post(root + "/preview", json=body)).json()["error_code"] == "WBS_PROPOSAL_APPROVED_SOURCES_REQUIRED"
        assert (await client.post(root + "/preview", json={**body, "provider": "model"})).json()["error_code"] == "WBS_PROPOSAL_PROVIDER_UNAVAILABLE"
        assert (await client.post(f"/projects/{other.project}/wbs-proposals/preview", json=body)).status_code == 404
        principal.role = api.role
        assert (await client.post(root + "/preview", json=body)).status_code == 403
        principal.role = s.author.role
        assert (await client.post(root + "/preview", json={**body, "tenant_id": str(other.tenant)})).status_code == 422
        receipts.extend((budget, budget))
        assert (await client.post(root + "/preview", json=body)).json()["error_code"] == "WBS_PROPOSAL_AMBIGUOUS_SOURCE"
        receipts.pop()
        preview = await client.post(root + "/preview", json=body)
        assert preview.status_code == 200, preview.text
        result = preview.json()
        assert await db.scalar(select(func.count()).select_from(WBSChangeSetORM)) == 0
        assert (await client.post(root + "/preview", json=body)).json()["digest"] == result["digest"]
        grouping, leaf = result["proposal"]["nodes"]
        assert grouping["name"] == group and leaf["name"] == label
        assert leaf["parent_ref"] == grouping["ref"] and leaf["work_package"]
        assert {origin["revision_id"] for origin in leaf["origins"]} == {
            str(schedule.evidence.revision_id), str(budget.evidence.revision_id),
        }
        draft = {"profile": profile, "expected_digest": result["digest"], "title": "Propuesta revisada"}
        await db.execute(update(ProjectORM).where(ProjectORM.id == s.project).values(wbs_max_levels=1))
        assert (await client.post(root + "/candidates", json=draft)).json()["error_code"] == "WBS_PROPOSAL_STALE"
        assert await db.scalar(select(func.count()).select_from(WBSChangeSetORM)) == 0
        flat = (await client.post(root + "/preview", json=body)).json()
        assert flat["proposal"]["nodes"][0]["parent_ref"] is None
        accept = await client.post(root + "/candidates", json={**draft, "expected_digest": flat["digest"]})
        assert accept.status_code == 201, accept.text
        assert accept.json()["status"] == "DRAFT"
    change = await db.scalar(select(WBSChangeSetORM))
    assert change is not None and change.status == "DRAFT" and change.submitted_at is None
    node = await db.scalar(select(WBSChangeSetNodeORM))
    assert node is not None and node.provenance["proposal"]["origins"] == leaf["origins"]
    assert not await db.scalar(select(func.count()).select_from(WBSBaselineORM))
    assert not await db.scalar(select(func.count()).select_from(WBSNodeORM))
