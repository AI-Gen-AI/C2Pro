"""Real ingestion, B1 decisions, and project coherence, with synthetic-only bytes.

The N4 response is a synthetic candidate used solely to exercise ADR-034.
Expected cross-document discrepancies are detected by the real parsers and
deterministic evaluator; no oracle or provider response supplies those facts.
"""

from __future__ import annotations

import hashlib
from io import BytesIO
from pathlib import Path
from uuid import uuid4

import docx
import fitz
import pytest
from sqlalchemy import select, text

from src.analysis.adapters.persistence.models import DocumentArtifactORM
from src.analysis.application import selective_review
from src.analysis.domain.selective_review import candidate_binding, enabled, risk_hash
from src.analysis.domain.trust import TrustState
from src.coherence.cross_document.triad import MILESTONE_RULE, SCOPE_RULE
from src.coherence.router import CoherenceEvaluateRequest, evaluate_project_coherence
from src.core.auth.models import User, UserRole
from src.core.processing_authority import ProcessingStage, acquire, bound_authority
from src.core.tasks import ingestion_tasks
from src.documents.domain.models import DocumentType
from src.documents.domain.upload_policy import UploadFormatError, require_upload_extension
from src.modules.hitl.adapters.persistence.project_review_grants import ProjectReviewGrantRepository
from src.modules.hitl.application.project_review_authorization import ProjectCapability
from tests.integration.document_flow.test_contract_schedule_completion_flow import (
    TRIPLET_DIR,
    _metadata,
    _project,
    _upload_and_ingest,
    worker,  # noqa: F401 - re-exported pytest fixture
)
from tests.modules.integration.grants_world import apply_grants_schema
from tests.unit.analysis.test_b1_selective_review import _risk

ROOT = Path(__file__).resolve().parents[5]
GATE = ROOT / "evals/fixtures/gate0"
SCHEDULE_RULE = "ADV-SCHDEAD-PROVISIONAL"
ECONOMIC_RULE = "DET-CRS-NEGMARGIN"
pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def selective_flags(monkeypatch):
    monkeypatch.setenv("C2PRO_AI_MOCK", "1")
    monkeypatch.setenv("C2PRO_SELECTIVE_REVIEW", "1")
    monkeypatch.setenv("C2PRO_N4_ENGINE", "review_global_v1")


async def _evaluate(db, user, project):
    await db.commit()
    return await evaluate_project_coherence(
        payload=CoherenceEvaluateRequest(
            project_id=project,
            low_budget_mode=True,
            include_rag_similarity=False,
        ),
        include_diagnostics=True,
        db=db,
        current_user=user,
        flags_service=None,
    )


async def _blocked(db, user, project):
    result = await _evaluate(db, user, project)
    assert result.overall_score is None
    assert result.score_reason == "contract_pending_approval"
    assert result.alerts == []
    assert not result.finding_signals
    assert (
        await db.scalar(
            text("SELECT count(*) FROM alerts WHERE project_id=:p AND rule_id IS NOT NULL"),
            {"p": project},
        )
        == 0
    )


async def _confirm_one_synthetic_finding(db, user, project, document, revision):
    """Use the actual B1 candidate/decision service, with a stubbed N4 response."""
    await _blocked(db, user, project)  # parse-to-N4 gap: must already be blocked
    await apply_grants_schema(db)
    reviewer = User(
        id=uuid4(),
        tenant_id=user.tenant_id,
        email=f"triad-{uuid4().hex}@example.invalid",
        role=UserRole.USER,
        is_active=True,
        is_verified=True,
        first_name="Synthetic",
        last_name="Reviewer",
    )
    db.add(reviewer)
    await db.commit()
    for capability in ProjectCapability:
        await ProjectReviewGrantRepository(db).grant(
            tenant_id=user.tenant_id,
            project_id=project,
            user_id=reviewer.id,
            capability=capability,
            granted_by=user.id,
            reason="synthetic isolated triad",
        )
    await db.commit()
    result = await acquire(
        db,
        tenant_id=user.tenant_id,
        document_id=document.id,
        revision_id=revision.revision_id,
        stage=ProcessingStage.ANALYSIS,
    )
    assert result.authority is not None
    await db.commit()
    run = str(uuid4())
    state = {
        "tenant_id": str(user.tenant_id),
        "project_id": str(project),
        "document_id": str(document.id),
        "document_revision_id": str(revision.revision_id),
        "doc_type": "contract",
        "n4_incremental_run_id": run,
        "n4_review_diagnostics": {
            "engine": "review_global_v1",
            "run_id": run,
            "diagnostics": {"control_coverage": [["EPC-02", "CON_RIESGO"]]},
        },
        "extracted_risks": [_risk(5)],
    }
    with bound_authority(result.authority):
        await selective_review.persist_provisional_run(state)
    await db.commit()
    await _blocked(db, user, project)  # no confirmed findings yet
    candidate = (
        await db.scalars(
            select(DocumentArtifactORM).where(
                DocumentArtifactORM.document_id == document.id,
                DocumentArtifactORM.trust_state == TrustState.PROPOSED.value,
            )
        )
    ).one()
    await selective_review.decide_finding(
        db,
        tenant=user.tenant_id,
        project=project,
        binding=candidate_binding(candidate),
        ordinal=0,
        finding_hash=risk_hash(candidate.payload["extracted_risks"][0]),
        actor=reviewer.id,
        action="CONFIRMED",
        reason=None,
    )
    await db.commit()
    assert (
        await db.scalar(
            text(
                "SELECT count(*) FROM document_artifacts WHERE document_id=:d "
                "AND trust_state='trusted' AND lifecycle_status='active'"
            ),
            {"d": document.id},
        )
        == 1
    )


async def _ingest(db, storage, user, project, filename, content, family):
    doc, rev = await _upload_and_ingest(
        db,
        storage,
        user,
        project,
        filename=filename,
        content=content,
        document_type=family,
    )
    assert rev.blob_hash == hashlib.sha256(content).hexdigest()
    if family in (DocumentType.BUDGET, DocumentType.SCHEDULE):
        await db.commit()
        outcome = await ingestion_tasks._run_document_analysis(
            tenant_id=user.tenant_id,
            document_id=doc.id,
        )
        expected = "parsed_pending_analysis" if filename.endswith(".pdf") else "analyzed"
        assert outcome["document_status"] == expected
        if filename.endswith(".pdf"):
            assert outcome["status"] == "structured_unassessed"
            assert not outcome["will_retry"]
        # The structured route does not create an N9/LLM analysis.
        assert not outcome["persisted"]
    return doc, rev


async def _assert_persisted_advisory(db, project, result, rule, *, locator=None):
    matching = [a for a in result.alerts if a.rule_id == rule]
    assert len(matching) == 1
    alert = matching[0]
    assert not any(s.rule_id == rule for s in result.finding_signals)
    # The quote is an actual excerpt of the persisted original, not synthetic N4 content.
    clause_text = await db.scalar(
        text("SELECT full_text FROM clauses WHERE id=CAST(:id AS uuid) AND project_id=:p"),
        {"id": alert.evidence.source_clause_id, "p": project},
    )
    assert alert.evidence.quote and alert.evidence.quote in clause_text
    await db.commit()
    metadata = await db.scalar(
        text("SELECT alert_metadata FROM alerts WHERE project_id=:p AND rule_id=:rule"),
        {"p": project, "rule": rule},
    )
    assert metadata["assessment_state"] == "PROVISIONAL"
    assert metadata["scoring_eligible"] is False
    if locator:
        sources = metadata["detection_evidence"]["structured_sources"]
        assert locator in {s["source_locator"] for s in sources}
        assert all(s.get("blob_sha256") for s in sources)
    return alert


async def test_gate0_original_three_discrepancies(db, worker, test_user):
    assert enabled()
    project = await _project(db, test_user.tenant_id)
    docs = {}
    for filename, family in (
        ("gate0_contract.pdf", DocumentType.CONTRACT),
        ("gate0_budget.xlsx", DocumentType.BUDGET),
        ("gate0_schedule.xlsx", DocumentType.SCHEDULE),
    ):
        docs[family] = await _ingest(
            db,
            worker,
            test_user,
            project,
            filename,
            (GATE / filename).read_bytes(),
            family,
        )
    budget, budget_rev = docs[DocumentType.BUDGET]
    schedule, schedule_rev = docs[DocumentType.SCHEDULE]
    budget_meta = await _metadata(db, budget.id)
    schedule_meta = await _metadata(db, schedule.id)
    total = budget_meta["stated_total_by_revision"][str(budget_rev.revision_id)]
    assert total["total"] == 15_350_000
    assert total["currencies"] == ["EUR"]
    assert total["source_locator"] == "BoQ!28"
    assert budget_meta["structured_extraction"]["units"] == 23
    assert schedule_meta["structured_extraction"]["units"] == 17
    assert schedule_meta["schedule_planned_finish"]["date"] == "2028-02-04"
    await _confirm_one_synthetic_finding(db, test_user, project, *docs[DocumentType.CONTRACT])
    result = await _evaluate(db, test_user, project)
    assert ECONOMIC_RULE in {a.rule_id for a in result.alerts}
    scope = await _assert_persisted_advisory(db, project, result, SCOPE_RULE, locator="BoQ!25")
    assert "Operation & Maintenance" in scope.message
    delay = await _assert_persisted_advisory(
        db, project, result, SCHEDULE_RULE, locator="Schedule!18"
    )
    assert "40 days" in delay.message
    assert "submitted commencement (not a contractual calendar date)" in delay.message
    assert {s.source_locator for s in delay.evidence.structured_sources} == {
        "Schedule!2",
        "Schedule!18",
    }
    assert not any(
        a.rule_id == MILESTONE_RULE for a in result.alerts
    )  # payment M1 is not an omitted milestone
    assert not any(s.rule_id == "DET-CRS-SCHDEAD" for s in result.finding_signals)


async def test_s7_with_missing_milestone_three_discrepancies(db, worker, test_user):
    project = await _project(db, test_user.tenant_id)
    word = docx.Document(BytesIO((TRIPLET_DIR / "triplet-contract.docx").read_bytes()))
    word.add_paragraph(
        "Hito M-99. El contratista deberá obtener la autorización de energización M-99 el 15 de mayo de 2027."
    )
    buf = BytesIO()
    word.save(buf)
    contract = await _ingest(
        db,
        worker,
        test_user,
        project,
        "synthetic-contract.docx",
        buf.getvalue(),
        DocumentType.CONTRACT,
    )
    for filename, family in (
        ("triplet-budget.xlsx", DocumentType.BUDGET),
        ("triplet-schedule.xlsx", DocumentType.SCHEDULE),
    ):
        await _ingest(
            db, worker, test_user, project, filename, (TRIPLET_DIR / filename).read_bytes(), family
        )
    await _confirm_one_synthetic_finding(db, test_user, project, *contract)
    result = await _evaluate(db, test_user, project)
    assert {"DET-CRS-CONBUD", ECONOMIC_RULE, SCHEDULE_RULE} <= {a.rule_id for a in result.alerts}
    missing = await _assert_persisted_advisory(
        db, project, result, MILESTONE_RULE, locator="Plan!2"
    )
    assert "M-99" in missing.message
    assert "not the missing activity" in missing.message
    assert not any(s.rule_id == "DET-CRS-SCHDEAD" for s in result.finding_signals)


def _pdf(lines):
    with fitz.open() as pdf:
        page = pdf.new_page()
        for i, line in enumerate(lines):
            page.insert_text((60, 60 + i * 20), line, fontsize=11)
        return pdf.tobytes()


async def test_pdf_text_only_not_structured_complete_and_mpp_still_unsupported(
    db, worker, test_user
):
    project = await _project(db, test_user.tenant_id)
    contract = await _ingest(
        db,
        worker,
        test_user,
        project,
        "synthetic-contract.docx",
        (TRIPLET_DIR / "triplet-contract.docx").read_bytes(),
        DocumentType.CONTRACT,
    )
    for filename, family, lines in (
        (
            "synthetic-budget.pdf",
            DocumentType.BUDGET,
            [
                "Item | Quantity | Unit price | Total",
                "Works | 1 | EUR 1500000 | EUR 1500000",
                "Grand total EUR 1500000",
            ],
        ),
        (
            "synthetic-schedule.pdf",
            DocumentType.SCHEDULE,
            [
                "Task | Start | Finish",
                "Foundations | 2027-01-04 | 2027-03-31",
                "Handover | 2027-08-02 | 2027-09-30",
            ],
        ),
    ):
        doc, _ = await _ingest(db, worker, test_user, project, filename, _pdf(lines), family)
        meta = await _metadata(db, doc.id)
        assert meta["structured_extraction"]["text_extracted"] is True
        assert meta["structured_extraction"]["state"] == "UNASSESSED"
        assert meta["structured_extraction"]["units"] == 0
    await _confirm_one_synthetic_finding(db, test_user, project, *contract)
    result = await _evaluate(db, test_user, project)
    assert not (
        {ECONOMIC_RULE, SCOPE_RULE, SCHEDULE_RULE, MILESTONE_RULE}
        & {a.rule_id for a in result.alerts}
    )
    with pytest.raises(UploadFormatError):
        require_upload_extension(DocumentType.SCHEDULE, ".mpp")
