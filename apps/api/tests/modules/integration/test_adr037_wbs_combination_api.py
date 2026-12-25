"""ADR-037 D1: real import, HTTP staging and a single governed PostgreSQL draft."""

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.analysis.adapters.persistence.models import DocumentArtifactORM
from src.core.auth.models import UserRole
from src.documents.adapters.persistence.models import DocumentORM
from src.modules.hitl.adapters.persistence.models import ReviewItemORM
from src.modules.hitl.domain.entities import ReviewStatus
from src.temporal.adapters.persistence.models import DocumentRevisionORM, ProjectEventORM
from src.wbs.adapters.http.governance_router import _candidate
from src.wbs.adapters.persistence.governance_models import WBSChangeSetNodeORM, WBSChangeSetORM
from src.wbs.adapters.persistence.models import WBSNodeORM
from src.wbs.imports.service import WBSImportService
from src.wbs.proposals.service import InitialProposalService
from tests.modules.integration.test_adr037_wbs_proposal_api import _fixture
from tests.modules.integration.test_pc2a1_wbs_governance_foundation import _scope, _user
from tests.modules.integration.test_pc2b3_wbs_import import PLANT_CSV, _wbs_document
from tests.modules.integration.test_pc2b3_wbs_import_api import _call


@pytest.mark.asyncio
@pytest.mark.parametrize(("profile", "label"), [("epc", "Montaje de estructura"), ("software", "Integración de datos")])
async def test_import_and_selected_proposal_materialize_once_in_one_draft(db: AsyncSession, monkeypatch, profile, label):
    scope = await _scope(db)
    other = await _scope(db)
    reader = await _user(db, scope.tenant, UserRole.VIEWER)
    schedule, budget, contract = _fixture(label)
    approved = True

    async def read_receipts(_session, tenant, project, _cutoff):
        assert (tenant, project) == (scope.tenant, scope.project)
        return schedule, budget

    async def read_contract(_session, tenant, project, revision, _cutoff):
        assert (tenant, project, revision) == (scope.tenant, scope.project, contract.revision_id)
        return contract if approved else None

    monkeypatch.setattr("src.wbs.proposals.service.read_health_source_receipts", read_receipts)
    monkeypatch.setattr("src.wbs.proposals.service.contract_receipt", read_contract)
    document_id, _ = await _wbs_document(db, scope, PLANT_CSV)
    parsed = await _call(db, scope, scope.author, "POST", "", {"document_id": str(document_id)})
    assert parsed.status_code == 201, parsed.text
    imported = parsed.json()
    proposal, digest = await InitialProposalService(db).preview(
        tenant=scope.tenant, project=scope.project, actor=scope.author, provider="deterministic", profile=profile,
    )
    selected = next(n for n in proposal.nodes if n.work_package and n.origins[0].family == "schedule")
    location = next(row["source_ref"] for row in imported["snapshot"]["rows"] if row["name"] == "Plant")
    assert await db.scalar(select(func.count()).select_from(WBSChangeSetORM)) == 0
    route = f"/{imported['id']}/candidates"
    combination = {
        "profile": profile, "expected_import_digest": imported["snapshot_digest"], "expected_proposal_digest": digest,
        "placements": [{"proposal_ref": selected.ref, "parent_import_ref": location}],
    }
    payload = {"title": "Combinación revisada", "combination": combination}
    assert (await _call(db, other, other.author, "POST", route, payload)).status_code == 404
    assert (await _call(db, scope, reader, "POST", route, payload)).status_code == 403
    assert (await _call(db, scope, scope.author, "POST", route, {"title": "Inyección", "combination": {
        **combination, "provider": "model",
    }})).status_code == 422
    for field, expected in (("expected_import_digest", "WBS_COMBINATION_STALE_IMPORT"),
                            ("expected_proposal_digest", "WBS_COMBINATION_STALE_PROPOSAL")):
        response = await _call(db, scope, scope.author, "POST", route, {
            **payload, "combination": {**combination, field: "sha256:" + "0" * 64},
        })
        assert response.status_code == 409 and response.json()["error_code"] == expected
    approved = False
    refused = await _call(db, scope, scope.author, "POST", route, payload)
    assert refused.status_code == 409 and refused.json()["error_code"] == "WBS_PROPOSAL_APPROVED_SOURCES_REQUIRED"
    assert await db.scalar(select(func.count()).select_from(WBSChangeSetORM)) == 0
    approved = True
    result = await _call(db, scope, scope.author, "POST", route, payload)
    assert result.status_code == 201, result.text
    draft = result.json()
    assert (draft["status"], draft["node_count"], draft["revision"]) == ("DRAFT", 5, 2)
    draft_id = UUID(draft["change_set_id"])
    change_set = await db.get(WBSChangeSetORM, draft_id)
    assert change_set is not None and change_set.submitted_at is None
    assert await db.scalar(select(func.count()).select_from(WBSChangeSetORM)) == 1
    assert await db.scalar(select(func.count()).select_from(WBSNodeORM).where(WBSNodeORM.project_id == scope.project)) == 0
    nodes = (await db.scalars(select(WBSChangeSetNodeORM).where(WBSChangeSetNodeORM.change_set_id == draft_id))).all()
    imported_nodes = [node for node in nodes if "import" in node.provenance]
    combined, = [node for node in nodes if "proposal" in node.provenance]
    anchor, = [node for node in imported_nodes if node.provenance["import"]["source_ref"] == location]
    assert len(imported_nodes) == 4 and combined.parent_id == anchor.node_id
    assert combined.provenance["proposal"]["origins"] == [selected.origins[0].model_dump(mode="json")]
    assert _candidate(combined).sources[0].model_dump() == {"kind": "schedule", "locator": "Cronograma!2"}
    assert _candidate(anchor).sources[0].model_dump() == {"kind": "import", "locator": location}
    comparison = await _call(db, scope, scope.author, "GET", f"/{imported['id']}/comparison",
                             params={"change_set_id": str(draft_id)})
    assert comparison.status_code == 200, comparison.text
    assert {row["status"] for row in comparison.json()["rows"]} == {"UNCHANGED"}


async def _put_approved_source(db: AsyncSession, scope, family, revision_id, source=None):
    """Seed the sealed records the existing Health queries expect; no fake receipt reader."""
    document_id, artifact_id, review_id, event_id = uuid4(), uuid4(), uuid4(), uuid4()
    now = datetime.now(UTC).replace(tzinfo=None)
    blob_hash = "a" * 64 if source is None else source.blob_sha256
    scoped = {"tenant_id": scope.tenant, "project_id": scope.project}
    db.add(DocumentORM(id=document_id, document_type=family, filename=f"synthetic-{family}.csv",
                       file_hash=blob_hash, created_by=scope.author.user_id, **scoped))
    await db.flush()
    db.add(DocumentRevisionORM(revision_id=revision_id, document_id=document_id, rev_no=1, blob_hash=blob_hash,
                               blob_key=f"synthetic/{revision_id}", valid_from=now, created_at=now, **scoped))
    await db.flush()
    binding = {"artifact_id": str(artifact_id), "artifact_version": 1, "artifact_hash": "b" * 64}
    payload = {} if source is None else {"structured_source": source.model_dump(mode="json")}
    db.add(DocumentArtifactORM(artifact_id=artifact_id, document_revision_id=revision_id, document_id=document_id,
                               artifact_version=1, artifact_hash=binding["artifact_hash"], payload=payload, **scoped))
    metadata = {"candidate_binding": binding}
    if source is not None:
        metadata["structured_trust_decision"] = {"event_id": str(event_id)}
        event = {**binding, "decided_by": str(scope.admin.user_id), "decision": "APPROVE",
                 "authority": "EXPLICIT_HUMAN_STRUCTURED_SOURCE_TRUST", "source_assessment": "HEALTH_USE_APPROVED",
                 "review_row_id": str(review_id), "health_use": payload["structured_source"]["health_use"]}
        db.add(ProjectEventORM(event_id=event_id, occurred_at=now, source_revision_id=revision_id,
                               event_type="structured_source.trust_decided", actor=f"user:{scope.admin.user_id}",
                               payload=event, **scoped))
    db.add(ReviewItemORM(id=review_id, item_id=artifact_id, document_id=document_id, item_type="source",
                         current_status=ReviewStatus.APPROVED, approved_at=now, sla_due_date=now,
                         approved_by=str(scope.admin.user_id), review_metadata=metadata, **scoped))
    await db.flush()
    return document_id, artifact_id, review_id


async def _blocked(db: AsyncSession, waiting: int, blocker: int) -> None:
    async with asyncio.timeout(5):
        while blocker not in await db.scalar(text("SELECT pg_blocking_pids(:pid)"), {"pid": waiting}):
            await asyncio.sleep(0.025)


@pytest.mark.asyncio
@pytest.mark.parametrize("replacement_first", [True, False])
async def test_contract_replacement_and_combined_materialization_serialize(
    db: AsyncSession, test_session_factory, monkeypatch, replacement_first: bool,
) -> None:
    scope = await _scope(db)
    schedule, budget, contract = _fixture("Montaje de estructura")
    document_id, artifact_id, review_id = await _put_approved_source(db, scope, "contract", contract.revision_id)
    for item in (schedule, budget):
        await _put_approved_source(db, scope, item.source.family, item.evidence.revision_id, item.source)
    import_document_id, _ = await _wbs_document(db, scope, PLANT_CSV)
    parsed = await _call(db, scope, scope.author, "POST", "", {"document_id": str(import_document_id)})
    assert parsed.status_code == 201, parsed.text
    imported = parsed.json()
    args = {"tenant": scope.tenant, "project": scope.project, "actor": scope.author,
            "provider": "deterministic", "profile": "epc"}
    proposal, digest = await InitialProposalService(db).preview(**args)
    # Even a replacement receipt for the same content and exact revision requires a new preview.
    review = await db.get(ReviewItemORM, review_id)
    original_approved_at = review.approved_at
    review.approved_at = original_approved_at - timedelta(seconds=1)
    await db.flush()
    same_tree, different_digest = await InitialProposalService(db).preview(**args)
    assert same_tree == proposal and different_digest != digest
    review.approved_at = original_approved_at
    await db.commit()
    node = next(node for node in proposal.nodes if node.work_package)
    payload = {"title": "Combinación y cambio concurrentes", "combination": {
        "profile": "epc", "expected_import_digest": imported["snapshot_digest"], "expected_proposal_digest": digest,
        "placements": [{"proposal_ref": node.ref, "parent_import_ref": None}],
    }}
    validation_finished, finish = asyncio.Event(), asyncio.Event()
    original = WBSImportService._combined_steps

    async def pause_after_validation(self, *args, **kwargs):
        steps = await original(self, *args, **kwargs)
        validation_finished.set()
        await finish.wait()
        return steps

    if not replacement_first:
        monkeypatch.setattr(WBSImportService, "_combined_steps", pause_after_validation)

    async with test_session_factory() as materialize, test_session_factory() as replacement:
        materialize_pid = await materialize.scalar(text("SELECT pg_backend_pid()"))
        replacement_pid = await replacement.scalar(text("SELECT pg_backend_pid()"))

        async def replace():
            # Same document lock as the trusted whole-document finalizer. Only its effect is seeded here.
            await replacement.execute(select(DocumentORM.id).where(DocumentORM.id == document_id).with_for_update())
            await replacement.execute(update(DocumentArtifactORM).where(DocumentArtifactORM.artifact_id == artifact_id)
                                      .values(lifecycle_status="superseded"))

        if replacement_first:
            await replace()
        staging = asyncio.create_task(_call(materialize, scope, scope.author, "POST",
                                           f"/{imported['id']}/candidates", payload))
        replacing = None
        try:
            if replacement_first:
                await _blocked(db, materialize_pid, replacement_pid)
                assert not staging.done()
                await replacement.commit()
                result = await asyncio.wait_for(staging, 5)
                assert result.status_code == 409 and result.json()["error_code"] == "WBS_PROPOSAL_APPROVED_SOURCES_REQUIRED"
            else:
                await asyncio.wait_for(validation_finished.wait(), 5)
                replacing = asyncio.create_task(replace())
                await _blocked(db, replacement_pid, materialize_pid)
                assert not replacing.done()
                finish.set()
                result = await asyncio.wait_for(staging, 5)
                assert result.status_code == 201 and result.json()["status"] == "DRAFT"
                await asyncio.wait_for(replacing, 5)
                await replacement.commit()
        finally:
            finish.set()
            for pending in (staging, replacing):
                if pending is not None and not pending.done():
                    pending.cancel()
                    await asyncio.gather(pending, return_exceptions=True)

    drafts = await db.scalar(select(func.count()).select_from(WBSChangeSetORM).where(
        WBSChangeSetORM.project_id == scope.project))
    assert drafts == (0 if replacement_first else 1)
    assert not await db.scalar(select(func.count()).select_from(WBSNodeORM).where(WBSNodeORM.project_id == scope.project))
