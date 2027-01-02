"""Un cronograma sintético **aprobado de verdad** en la base de datos migrada.

Los planes de compra sólo dan por buena una fecha confirmada mientras el vínculo apunte a la
revisión del cronograma que está aprobada ahora mismo. Escribir el evento de vínculo a mano ya no
basta: hace falta la cadena completa (documento, revisión, artefacto con `structured_source`,
decisión de confianza y fila de revisión). Aquí se construye llamando a los servicios de
producción, igual que `tests/modules/integration/test_adr037_approved_need_date_pg.py`, pero sobre
la base migrada que usan las pruebas de integración del plan.
"""

from __future__ import annotations

from uuid import UUID, uuid4

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.analysis.application.canonical_structured_wbs_links import (
    APPROVAL,
    ApproveStructuredWBSLinkService,
    ImmutableXLSXRowReader,
)
from src.analysis.application.structured_source_trust import RequestStructuredSourceTrustService
from src.core.auth.models import Tenant, User, UserRole
from src.documents.adapters.parsers.excel_file_parser import ExcelFileParser
from src.documents.adapters.persistence.models import DocumentORM
from src.documents.domain.models import DocumentType
from src.health.domain.source_approval import MilestoneLink, ScheduleBaselineUse
from tests.modules.integration.test_adr032_structured_source_trust_pg import (
    _decide,
    _document,
    _Storage,
    _verifier,
    _workbook,
)
from tests.modules.integration.test_pc2a1_wbs_governance_foundation import _user

LOCATOR = "Sheet!2"


def _role(document: UUID) -> ScheduleBaselineUse:
    return ScheduleBaselineUse(
        role="schedule_baseline",
        contract_document_id=document,
        milestones=(
            MilestoneLink(
                key="ACT-100", clause_code="4.1.2", quote_contains="synthetic clause", completion=True
            ),
        ),
    )


async def _second_admin(db: AsyncSession, tenant: UUID, actor: UUID) -> UUID:
    """El aprobador es otra persona del mismo tenant: la decisión no puede ser de quien pide."""
    existing = await db.scalar(
        select(User).where(User.tenant_id == tenant, User.id != actor, User.role == UserRole.ADMIN)
    )
    if existing is not None:
        existing.clerk_user_id = f"clerk-approved-schedule-{existing.id.hex}"
        await db.commit()
        return existing.id
    created = await _user(db, tenant, UserRole.ADMIN)
    await db.execute(
        update(User)
        .where(User.id == created.user_id)
        .values(clerk_user_id=f"clerk-approved-schedule-{uuid4().hex}")
    )
    await db.commit()
    return created.user_id


async def approved_schedule(
    db: AsyncSession,
    sessionmaker,
    tmp_path,
    *,
    tenant: UUID,
    project: UUID,
    actor: UUID,
    node: UUID,
    baseline: UUID,
    document=None,
    revision_of: UUID | None = None,
) -> dict:
    """Sube y aprueba un cronograma del proyecto y lo vincula al nodo.

    Devuelve el documento y la revisión aprobada. Con `document` reutiliza uno ya creado (para
    aprobar una revisión nueva del mismo documento); con `revision_of` reutiliza su revisión.
    """
    await db.execute(
        update(Tenant)
        .where(Tenant.id == tenant)
        .values(settings={"hitl_project_authorization": {"mode": "off"}})
    )
    # Quien pide la aprobación tiene que ser una persona autenticada.
    await db.execute(
        update(User).where(User.id == actor).values(clerk_user_id=f"clerk-requester-{actor.hex}")
    )
    await db.commit()
    world = {"tenant": tenant, "project": project, "actor": actor, "node": node}
    storage = _Storage()
    if document is None:
        document = await _document(db, world, tmp_path, storage, family="schedule")
        # El hito se ancla a un contrato del proyecto, que es otro documento.
        contract = await _document(db, world, tmp_path, storage, family="schedule")
        await db.execute(
            update(DocumentORM).where(DocumentORM.id == contract["document"]).values(
                document_type=DocumentType.CONTRACT
            )
        )
        document["contract"] = contract["document"]
        await db.commit()
    else:
        # Una revisión más del mismo documento: mismo nombre, contenido distinto.
        path = tmp_path / f"schedule-{uuid4().hex[:6]}.xlsx"
        digest = _workbook(path, "schedule", node, extra=" v2")
        key = f"synthetic/adr037/{uuid4()}.xlsx"
        storage.mapping[key] = path
        from datetime import UTC, datetime

        from src.temporal.adapters.persistence.models import DocumentRevisionORM

        now = datetime.now(UTC).replace(tzinfo=None)
        await db.execute(
            update(DocumentRevisionORM)
            .where(DocumentRevisionORM.revision_id == revision_of)
            .values(valid_to=now)
        )
        revision = uuid4()
        db.add(
            DocumentRevisionORM(
                revision_id=revision, tenant_id=tenant, project_id=project,
                document_id=document["document"], rev_no=2, parent_revision_id=revision_of,
                blob_hash=digest, blob_key=key, valid_from=now, created_at=now,
            )
        )
        await db.commit()
        document = {**document, "revision": revision, "digest": digest, "path": path}

    approver = await _second_admin(db, tenant, actor)
    async with sessionmaker() as session:
        receipt = await RequestStructuredSourceTrustService(session, _verifier(storage)).execute(
            tenant_id=tenant, document_id=document["document"], revision_id=document["revision"],
            actor_user_id=actor, idempotency_key=f"plan-req-{uuid4()}",
            reason="Human requests approval of the baseline",
            health_use=_role(document["contract"]),
        )
        await session.commit()
    await _decide(
        sessionmaker, storage, world, receipt, "APPROVE", actor=approver, key=f"plan-dec-{uuid4()}"
    )
    reader = ImmutableXLSXRowReader(storage, ExcelFileParser())
    async with sessionmaker() as session:
        link = await ApproveStructuredWBSLinkService(session, reader).execute(
            tenant_id=tenant, project_id=project, actor_user_id=actor, family="schedule",
            source_document_id=document["document"], source_revision_id=document["revision"],
            expected_blob_hash=document["digest"], source_locator=LOCATOR,
            expected_wbs_baseline_id=baseline, expected_wbs_node_id=node,
            approval=APPROVAL, idempotency_key=f"plan-link-{uuid4()}",
            reason="Human selects this exact activity",
        )
        await session.commit()
    return {"document": document, "link_event_id": link.event_id, "approver": approver,
            "revision": document["revision"], "storage": storage, "tmp_path": tmp_path}
