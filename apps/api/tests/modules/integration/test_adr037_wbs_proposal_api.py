"""ADR-037 first proposal: real HTTP, draft persistence and authority checks on PostgreSQL."""

from contextlib import asynccontextmanager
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
from src.wbs.adapters.http.proposal_router import router
from src.wbs.adapters.persistence.governance_models import (
    WBSBaselineORM,
    WBSChangeSetNodeORM,
    WBSChangeSetORM,
)
from src.wbs.adapters.persistence.models import WBSNodeORM
from src.wbs.domain.governance import ControlLevel
from tests.modules.integration.test_pc2a1_wbs_governance_foundation import (
    _baseline_one,
    _scope,
    _user,
)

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
    approved_contract = contract
    principal = SimpleNamespace(tenant_id=s.tenant, id=s.author.user_id, role=s.author.role)

    async def read_receipts(_db, tenant, project, _cutoff):
        assert (tenant, project) == (s.tenant, s.project)
        return tuple(receipts)

    async def read_contract(_db, tenant, project, revision, _cutoff):
        assert (tenant, project, revision) == (s.tenant, s.project, contract.revision_id)
        return approved_contract

    monkeypatch.setattr("src.wbs.proposals.service.read_health_source_receipts", read_receipts)
    monkeypatch.setattr("src.wbs.proposals.service.contract_receipt", read_contract)
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(router)

    @asynccontextmanager
    async def tenant_session(tenant):
        assert tenant == s.tenant
        yield db

    monkeypatch.setattr("src.wbs.adapters.http.proposal_router.get_session_with_tenant", tenant_session)
    app.dependency_overrides[get_current_user] = lambda: principal
    root = f"/projects/{s.project}/wbs-proposals"
    body = {"provider": "deterministic", "profile": profile}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        assert (await client.post(root + "/preview", json=body)).json()["error_code"] == "WBS_PROPOSAL_APPROVED_SOURCES_REQUIRED"
        assert (await client.post(root + "/preview", json={**body, "provider": "model", "request_id": str(uuid4())})).json()["error_code"] == "WBS_PROPOSAL_PROVIDER_UNAVAILABLE"
        assert (await client.post(f"/projects/{other.project}/wbs-proposals/preview", json=body)).status_code == 404
        principal.role = api.role
        assert (await client.post(root + "/preview", json=body)).status_code == 403
        principal.role = s.author.role
        assert (await client.post(root + "/preview", json={**body, "tenant_id": str(other.tenant)})).status_code == 422
        receipts.extend((budget, budget))
        assert (await client.post(root + "/preview", json=body)).json()["error_code"] == "WBS_PROPOSAL_AMBIGUOUS_SOURCE"
        receipts.pop()
        approved_contract = None
        assert (await client.post(root + "/preview", json=body)).json()["error_code"] == "WBS_PROPOSAL_APPROVED_SOURCES_REQUIRED"
        approved_contract = contract
        original_budget = receipts[-1]
        for bad_description in (None, "  ", "100"):
            incomplete = budget.source.health_budget_rows[0].model_copy(update={"description": bad_description})
            receipts[-1] = UseReceipt(budget.document_id, budget.evidence, budget.source.model_copy(
                update={"health_budget_rows": (incomplete,)},
            ))
            rejected = await client.post(root + "/preview", json=body)
            assert rejected.status_code == 409
            assert rejected.json()["error_code"] == "WBS_PROPOSAL_SOURCE_SCOPE_UNAVAILABLE"
            assert await db.scalar(select(func.count()).select_from(WBSChangeSetORM)) == 0
        receipts[-1] = original_budget
        assert (await client.post(root + "/preview", json={**body, "profile": "unsupported"})).json()["error_code"] == "WBS_PROPOSAL_UNSUPPORTED_PROFILE"
        implicit_epc = (await client.post(root + "/preview", json={"provider": "deterministic"})).json()
        assert implicit_epc["proposal"]["profile"] == "epc"
        await db.execute(update(ProjectORM).where(ProjectORM.id == s.project).values(project_type="infrastructure"))
        assert (await client.post(root + "/preview", json={"provider": "deterministic"})).json()["error_code"] == "WBS_PROPOSAL_PROFILE_REQUIRED"
        preview = await client.post(root + "/preview", json=body)
        assert preview.status_code == 200, preview.text
        result = preview.json()
        assert await db.scalar(select(func.count()).select_from(WBSChangeSetORM)) == 0
        assert (await client.post(root + "/preview", json=body)).json()["digest"] == result["digest"]
        grouping, *leaves = result["proposal"]["nodes"]
        assert grouping["name"] == group and len(leaves) == 2
        assert all(leaf["name"] == label and leaf["parent_ref"] == grouping["ref"] and leaf["work_package"]
                   for leaf in leaves)
        assert {leaf["origins"][0]["revision_id"] for leaf in leaves} == {
            str(schedule.evidence.revision_id), str(budget.evidence.revision_id),
        }
        assert all(len(leaf["origins"]) == 1 for leaf in leaves)
        draft = {"profile": profile, "expected_digest": result["digest"], "title": "Propuesta revisada"}
        await db.execute(update(ProjectORM).where(ProjectORM.id == s.project).values(wbs_max_levels=1))
        assert (await client.post(root + "/candidates", json=draft)).json()["error_code"] == "WBS_PROPOSAL_STALE"
        assert await db.scalar(select(func.count()).select_from(WBSChangeSetORM)) == 0
        flat = (await client.post(root + "/preview", json=body)).json()
        assert flat["proposal"]["nodes"][0]["parent_ref"] is None
        await db.execute(update(ProjectORM).where(ProjectORM.id == s.project).values(wbs_max_levels=4))
        accept = await client.post(root + "/candidates", json=draft)
        assert accept.status_code == 201, accept.text
        assert accept.json()["status"] == "DRAFT"
    change = await db.scalar(select(WBSChangeSetORM))
    assert change is not None and change.status == "DRAFT" and change.submitted_at is None
    nodes = list((await db.scalars(select(WBSChangeSetNodeORM))).all())
    assert len(nodes) == 3
    packages = [node for node in nodes if node.control_level == ControlLevel.WORK_PACKAGE.value]
    parent = next(candidate for candidate in nodes if candidate.node_id == packages[0].parent_id)
    assert parent.name == group and parent.parent_id is None
    assert all(package.parent_id == parent.node_id for package in packages)
    assert {package.provenance["proposal"]["origins"][0]["locator"] for package in packages} == {
        leaf["origins"][0]["locator"] for leaf in leaves
    }
    assert not await db.scalar(select(func.count()).select_from(WBSBaselineORM))
    assert not await db.scalar(select(func.count()).select_from(WBSNodeORM))


async def test_existing_baseline_is_refused_before_source_loading(db: AsyncSession, monkeypatch) -> None:
    s = await _scope(db)
    await _baseline_one(db, s)

    async def never_read(*args):
        pytest.fail("A first-WBS proposal must not load sources once a baseline exists")

    from src.wbs.proposals.service import InitialProposalService, ProposalConflict

    monkeypatch.setattr("src.wbs.proposals.service.read_health_source_receipts", never_read)
    with pytest.raises(ProposalConflict) as exc:
        await InitialProposalService(db).preview(tenant=s.tenant, project=s.project, actor=s.author,
                                                provider="deterministic", profile="epc")
    assert exc.value.code == "WBS_PROPOSAL_BASELINE_EXISTS"


async def test_model_preview_never_approves_and_every_human_decision_is_explicit(db: AsyncSession, monkeypatch) -> None:
    from contextlib import asynccontextmanager

    from src.config import settings
    from src.temporal.adapters.persistence.models import ProjectEventORM
    from src.wbs.proposals.contracts import WBSInitialProposal, WBSProposedNode

    s = await _scope(db)
    schedule, budget, contract = _fixture("Montaje sintético")
    calls = []

    async def read_receipts(_db, tenant, project, _cutoff):
        assert (tenant, project) == (s.tenant, s.project)
        return (schedule, budget)

    async def read_contract(_db, tenant, project, revision, _cutoff):
        assert (tenant, project, revision) == (s.tenant, s.project, contract.revision_id)
        return contract

    class Model:
        def __init__(self, request_id):
            self.request_id = request_id

        async def propose(self, context):
            calls.append(self.request_id)
            origins = tuple(row.origin for row in context.rows)
            return WBSInitialProposal(provider="model", profile="epc", nodes=(
                WBSProposedNode(ref="n1", name="Obra", work_package=False, rationale="Alcance agrupado", origins=origins),
                WBSProposedNode(ref="n2", parent_ref="n1", name="Montaje", work_package=True, rationale="Dos fuentes", origins=origins),
                WBSProposedNode(ref="n3", parent_ref="n1", name="Ensayo", work_package=True, rationale="Fuente de obra", origins=origins),
            ))

    @asynccontextmanager
    async def tenant_session(tenant):
        assert tenant == s.tenant
        yield db

    monkeypatch.setattr(settings, "wbs_live_model_enabled", True)
    monkeypatch.setattr(settings, "anthropic_api_key", "unused-synthetic-test-value")
    monkeypatch.setattr("src.wbs.proposals.model_workflow.ModelProposalProvider", Model)
    monkeypatch.setattr("src.wbs.proposals.model_workflow.get_session_with_tenant", tenant_session)
    monkeypatch.setattr("src.wbs.adapters.http.proposal_router.get_session_with_tenant", tenant_session)
    monkeypatch.setattr("src.wbs.proposals.service.read_health_source_receipts", read_receipts)
    monkeypatch.setattr("src.wbs.proposals.service.contract_receipt", read_contract)
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(router)
    principal = SimpleNamespace(tenant_id=s.tenant, id=s.author.user_id, role=s.author.role)
    app.dependency_overrides[get_current_user] = lambda: principal
    root = f"/projects/{s.project}/wbs-proposals"
    request_id = str(uuid4())
    body = {"provider": "model", "profile": "epc", "request_id": request_id}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        assert (await client.get(root + "/providers")).json()["providers"] == ["deterministic", "model"]
        first = await client.post(root + "/preview", json=body)
        assert first.status_code == 200, first.text
        preview = first.json()
        assert (await client.post(root + "/preview", json=body)).json() == preview and len(calls) == 1
        assert await db.scalar(select(func.count()).select_from(WBSChangeSetORM)) == 0
        event = await db.scalar(select(ProjectEventORM).where(ProjectEventORM.event_type == "wbs.proposal.previewed"))
        assert event is not None and event.payload["proposal"] == preview["proposal"]
        request = {"request_id": request_id, "expected_digest": preview["digest"], "title": "Revisión humana",
                   "profile": "epc"}
        choices = [{"ref": "n1", "decision": "accept"}, {"ref": "n2", "decision": "edit", "name": "Montaje revisado"},
                   {"ref": "n3", "decision": "discard"}]
        stage = root + "/model-candidates"
        assert (await client.post(stage, json={**request, "decisions": choices[:2]})).json()["error_code"] == "WBS_PROPOSAL_EXPLICIT_DECISIONS_REQUIRED"
        assert (await client.post(stage, json={**request, "decisions": [dict(choices[0], decision="discard"), *choices[1:]]})).json()["error_code"] == "WBS_PROPOSAL_DISCARDED_PARENT"
        principal.id = s.admin.user_id
        assert (await client.post(stage, json={**request, "decisions": choices})).json()["error_code"] == "WBS_PROPOSAL_PREVIEW_UNAVAILABLE"
        principal.id = s.author.user_id
        assert await db.scalar(select(func.count()).select_from(WBSChangeSetORM)) == 0
        assert (await client.post(stage, json={**request, "decisions": choices, "approve": True})).status_code == 422
        created = await client.post(stage, json={**request, "decisions": choices})
        assert created.status_code == 201 and created.json()["status"] == "DRAFT", created.text
        assert (await client.post(stage, json={**request, "decisions": choices})).json()["error_code"] == "WBS_PROPOSAL_ALREADY_STAGED"
    nodes = list((await db.scalars(select(WBSChangeSetNodeORM))).all())
    assert {node.name for node in nodes} == {"Obra", "Montaje revisado"}
    assert all(node.provenance["proposal"]["label"] == "propuesto por C2Pro" for node in nodes)
    assert not await db.scalar(select(func.count()).select_from(WBSBaselineORM))
    assert not await db.scalar(select(func.count()).select_from(WBSNodeORM))
