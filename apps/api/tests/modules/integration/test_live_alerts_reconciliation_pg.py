"""TS-INT-LIVE-ALERTS-001 - living RISK alerts across revisions, on REAL PostgreSQL.

Seeds revision A with four alerts (open, open, acknowledged, dismissed) plus a foreign-tenant
alert, then reconciles revision B and checks lifecycle, history, human decisions and isolation.
"""

from __future__ import annotations

from datetime import datetime
from uuid import uuid4

import pytest

from src.analysis.adapters.persistence.models import Alert, Analysis, DocumentArtifactORM
from src.analysis.application.risk_alert_reconciliation import (
    RESOLVED_REASON,
    ReconcileContext,
    reconcile_risk_alerts,
)
from src.analysis.domain.enums import (
    AlertSeverity,
    AlertStatus,
    AlertType,
    AnalysisStatus,
    AnalysisType,
)
from src.core.approval import ApprovalStatus
from src.core.auth.models import Tenant, User
from src.documents.adapters.persistence.models import ClauseORM, DocumentORM
from src.projects.adapters.persistence.models import ProjectORM
from src.temporal.adapters.persistence.models import DocumentRevisionORM

pytestmark = pytest.mark.asyncio

KEEP = "A retention of 5% shall be withheld from each payment."
GONE = "The Contractor shall pay liquidated damages of 0.5% per day."
ACK = "Payment shall be made within ninety (90) days of invoice."
DISMISSED = "Liability is capped at the total contract price."
DISMISSED_CHANGED = "Liability is capped at fifty percent of the total contract price."


async def _tenant(db, label: str):
    tenant = Tenant(id=uuid4(), name=label, slug=f"{label}-{uuid4().hex[:6]}", subscription_plan="professional", is_active=True)
    db.add(tenant)
    await db.commit()
    user = User(id=uuid4(), tenant_id=tenant.id, email=f"{uuid4().hex[:6]}@example.com", first_name="T", last_name="U", role="admin")
    db.add(user)
    project = ProjectORM(id=uuid4(), tenant_id=tenant.id, name=label, code=f"C-{uuid4().hex[:5]}", start_date=datetime.now())
    db.add(project)
    await db.commit()
    return tenant, user, project


async def _revision_with_artifact(db, tenant, project, document, rev_no, texts, parent=None):
    rev = DocumentRevisionORM(
        revision_id=uuid4(), document_id=document.id, project_id=project.id, tenant_id=tenant.id,
        rev_no=rev_no, parent_revision_id=parent, blob_hash=uuid4().hex + uuid4().hex, blob_key=f"k/{uuid4().hex}",
    )
    db.add(rev)
    await db.flush()
    clauses = []
    for index, text in enumerate(texts):
        clause = ClauseORM(id=uuid4(), tenant_id=tenant.id, project_id=project.id, document_id=document.id,
                           revision_id=rev.revision_id, clause_code=f"{rev_no}.{index}", full_text=text)
        db.add(clause)
        clauses.append(clause)
    await db.flush()
    return rev, clauses


def _alert(tenant, project, analysis, status, quote, clause=None, approval=ApprovalStatus.PENDING, reviewer=None):
    raw = {"title": f"Riesgo {quote[:12]}", "clause_ref": "9.9", "source_quote": quote}
    return Alert(
        id=uuid4(), tenant_id=tenant.id, project_id=project.id, analysis_id=analysis.id, severity=AlertSeverity.HIGH,
        alert_type=AlertType.RISK, title=raw["title"], message="m", description="d", status=status,
        approval_status=approval, alert_metadata={"raw": raw}, source_clause_id=clause,
        reviewed_by=reviewer, review_comment="decisión humana" if reviewer else None,
    )


async def _seed(db):
    tenant, user, project = await _tenant(db, "live")
    document = DocumentORM(id=uuid4(), project_id=project.id, tenant_id=tenant.id, document_type="contract",
                           filename="c.pdf", upload_status="parsed", file_hash="a" * 64, version=1, created_by=user.id)
    db.add(document)
    await db.flush()
    rev_a, clauses_a = await _revision_with_artifact(db, tenant, project, document, 1, [KEEP, GONE, ACK, DISMISSED])
    artifact = DocumentArtifactORM(artifact_id=uuid4(), document_id=document.id, document_revision_id=rev_a.revision_id,
                                   project_id=project.id, tenant_id=tenant.id, payload={}, artifact_version=1,
                                   artifact_hash="b" * 64, trust_state="trusted", lifecycle_status="active")
    db.add(artifact)
    await db.flush()
    analysis = Analysis(id=uuid4(), tenant_id=tenant.id, project_id=project.id, analysis_type=AnalysisType.RISK,
                        status=AnalysisStatus.COMPLETED, source_artifact_id=artifact.artifact_id, alerts_count=4)
    db.add(analysis)
    await db.flush()
    alerts = {
        "keep": _alert(tenant, project, analysis, AlertStatus.OPEN, KEEP, clauses_a[0].id),
        "gone": _alert(tenant, project, analysis, AlertStatus.OPEN, GONE, clauses_a[1].id),
        "ack": _alert(tenant, project, analysis, AlertStatus.ACKNOWLEDGED, ACK, approval=ApprovalStatus.APPROVED, reviewer=user.id),
        "dismissed": _alert(tenant, project, analysis, AlertStatus.DISMISSED, DISMISSED, approval=ApprovalStatus.REJECTED, reviewer=user.id),
    }
    alerts["dismissed"].alert_metadata["raw"]["clause_ref"] = "7.1"
    db.add_all(alerts.values())
    await db.commit()
    return tenant, user, project, document, rev_a, alerts


async def _revision_b(db, tenant, project, document, rev_a, texts):
    rev_b, clauses_b = await _revision_with_artifact(db, tenant, project, document, 2, texts, rev_a.revision_id)
    await db.commit()
    return rev_b, clauses_b


class _DTO:
    def __init__(self, raw):
        self.alert_metadata = {"raw": raw, "source_provenance": {"verification_status": "VERIFIED", "revision": "B"}}
        self.description = "nueva descripción"
        self.source_clause_id = None


async def test_reconciles_every_state_and_keeps_human_decisions(db):
    tenant, user, project, document, rev_a, alerts = await _seed(db)
    rev_b, clauses_b = await _revision_b(db, tenant, project, document, rev_a, [KEEP, ACK.replace("ninety (90)", "sixty (60)"), DISMISSED_CHANGED, "Nueva penalidad por retraso grave."])
    risks = [
        {"title": "Liability", "clause_ref": "7.1", "source_quote": DISMISSED_CHANGED},
        {"title": "Nueva", "clause_ref": "8.1", "source_quote": "Nueva penalidad por retraso grave."},
    ]
    ctx = ReconcileContext(tenant.id, project.id, document.id, rev_b.revision_id)
    create = await reconcile_risk_alerts(db, ctx, risks, [_DTO(r) for r in risks])
    await db.commit()

    assert create == [1]  # only the genuinely new finding becomes a new alert
    rows = {key: await db.get(Alert, alert.id) for key, alert in alerts.items()}
    for row in rows.values():
        await db.refresh(row)

    assert rows["keep"].status == AlertStatus.OPEN and rows["keep"].source_clause_id == clauses_b[0].id
    assert rows["gone"].status == AlertStatus.RESOLVED
    assert rows["gone"].resolution_notes.startswith(RESOLVED_REASON)
    assert rows["gone"].alert_metadata["resolution_reason"] == "revision_superseded"
    assert rows["ack"].status == AlertStatus.RESOLVED
    assert rows["ack"].reviewed_by == user.id and rows["ack"].review_comment == "decisión humana"
    ack_history = rows["ack"].alert_metadata["history"][-1]
    assert ack_history["previous_status"] == "acknowledged" and ack_history["previous_decision"]["reviewed_by"] == str(user.id)

    dismissed = rows["dismissed"]
    assert dismissed.status == AlertStatus.OPEN and dismissed.approval_status == ApprovalStatus.PENDING
    assert dismissed.reviewed_by == user.id  # the decision on A stays recorded
    entry = dismissed.alert_metadata["history"][-1]
    assert entry["outcome"] == "reopened" and "Reabierta" in entry["reason"]
    assert entry["previous_decision"]["comment"] == "decisión humana"
    assert dismissed.alert_metadata["raw"]["source_quote"] == DISMISSED_CHANGED

    assert ctx.result["created"] == 1
    assert sorted(change["outcome"] for change in ctx.result["changes"]) == ["kept", "reopened", "resolved", "resolved"]


async def test_does_not_touch_another_tenant_or_another_document(db):
    tenant, user, project, document, rev_a, alerts = await _seed(db)
    other_tenant, _, other_project = await _tenant(db, "other")
    other_doc = DocumentORM(id=uuid4(), project_id=other_project.id, tenant_id=other_tenant.id, document_type="contract",
                            filename="o.pdf", upload_status="parsed", file_hash="c" * 64, version=1, created_by=user.id)
    db.add(other_doc)
    await db.flush()
    other_rev, other_clauses = await _revision_with_artifact(db, other_tenant, other_project, other_doc, 1, [GONE])
    art = DocumentArtifactORM(artifact_id=uuid4(), document_id=other_doc.id, document_revision_id=other_rev.revision_id,
                              project_id=other_project.id, tenant_id=other_tenant.id, payload={}, artifact_version=1,
                              artifact_hash="d" * 64, trust_state="trusted", lifecycle_status="active")
    db.add(art)
    await db.flush()
    other_analysis = Analysis(id=uuid4(), tenant_id=other_tenant.id, project_id=other_project.id, analysis_type=AnalysisType.RISK,
                              status=AnalysisStatus.COMPLETED, source_artifact_id=art.artifact_id)
    db.add(other_analysis)
    await db.flush()
    foreign = _alert(other_tenant, other_project, other_analysis, AlertStatus.OPEN, GONE)
    db.add(foreign)
    await db.commit()

    rev_b, _ = await _revision_b(db, tenant, project, document, rev_a, ["sin nada relevante"])
    await reconcile_risk_alerts(db, ReconcileContext(tenant.id, project.id, document.id, rev_b.revision_id), [], [])
    await db.commit()
    await db.refresh(foreign)
    assert foreign.status == AlertStatus.OPEN
    assert "history" not in (foreign.alert_metadata or {})


async def test_first_revision_has_nothing_to_reconcile(db):
    tenant, user, project, document, rev_a, alerts = await _seed(db)
    ctx = ReconcileContext(tenant.id, project.id, document.id, rev_a.revision_id)
    risks = [{"title": "X", "source_quote": KEEP}]
    assert await reconcile_risk_alerts(db, ctx, risks, [_DTO(risks[0])]) == [0]
    assert ctx.result["changes"] == []


