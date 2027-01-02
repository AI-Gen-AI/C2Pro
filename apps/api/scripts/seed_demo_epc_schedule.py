"""Cronograma sintético de Demo-EPC-01: el documento aprobado del que cuelgan los plazos.

El sembrado de plazos (``seed_demo_epc_packages_timing.py``) escribía la fecha en obra y se
inventaba el vínculo. Con la regla del plan, una fecha sólo cuenta si el vínculo apunta a la
revisión del cronograma que está aprobada ahora mismo, así que la demo necesita un cronograma
de verdad: este script lo genera, lo sube como documento del proyecto, pide y registra su
aprobación con papel ``schedule_baseline`` y enlaza el nodo WBS de cada paquete con su fila.

Nada de eventos escritos a mano: la aprobación y el vínculo los crean los servicios de
producción, y el script se para si alguno no sale. Las fechas y las actividades salen de
``DEMO_PACKAGES``, la misma ficha que usa el sembrado de plazos, para que no puedan separarse.

Uso::

    python apps/api/scripts/seed_demo_epc_schedule.py \
        --tenant-id <UUID> --project-id <UUID> --dry-run
    python apps/api/scripts/seed_demo_epc_schedule.py \
        --tenant-id <UUID> --project-id <UUID> --confirm

Códigos de salida: 0 correcto (o simulación), 1 argumentos o datos inválidos, 2 el proyecto o
algún paquete no existe, 3 sin ``--confirm``.

En un entorno ya sembrado (el piloto), este es el orden y hay que respetarlo:

1. ``seed_demo_epc_schedule.py --confirm`` — sube y aprueba el cronograma, y enlaza cada nodo.
2. ``seed_demo_epc_packages_timing.py --confirm`` — escribe el plazo de cada paquete leyendo
   esos vínculos.

Si el cronograma se vuelve a subir y se aprueba como **revisión nueva** del mismo documento, los
vínculos anteriores dejan de ser los vigentes: hay que volver a ejecutar el paso 1 (crea la
revisión y enlaza de nuevo) y después el paso 2, que se niega a escribir mientras la fecha del
cronograma aprobado no coincida con la ficha. No hay atajo: los dos pasos, en ese orden.
"""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any
from uuid import UUID

from scripts.seed_demo_epc_packages_timing import DEMO_CONFIRMING_USER

# El usuario sintético al que se atribuye la aprobación de la línea base. Es otro distinto del
# que la pide: el servicio no admite que una persona se apruebe su propia fuente.
DEMO_APPROVING_USER = UUID("00000000-0000-4000-8000-0000000d3e02")

# Las columnas que lee el lector canónico de filas de cronograma.
SCHEDULE_HEADER = ("Task", "Start Date", "End Date", "Duration", "Activity ID", "WBS Node ID")


@dataclass(frozen=True, slots=True)
class ScheduleRow:
    """Una fila del cronograma: la actividad que fija la fecha de un paquete."""

    task: str
    start: date
    activity: str
    node: UUID

    @property
    def end(self) -> date:
        # Un día de duración: lo que fija la fecha es el arranque de la actividad, no su final.
        return self.start + timedelta(days=1)

    @property
    def duration(self) -> int:
        return 1


def schedule_rows(packages: Sequence[Any], nodes: dict[str, UUID]) -> list[ScheduleRow]:
    """Las filas del cronograma, una por paquete con actividad y fecha en la ficha.

    ``packages`` son los ``DemoPackage`` del sembrado de plazos; ``nodes`` lleva el nodo WBS de
    cada referencia, leído de la base (la ficha trae nombres, no identificadores).
    """

    rows: list[ScheduleRow] = []
    for item in packages:
        if item.activity_key is None or item.required_on_site is None:
            continue
        node = nodes.get(item.reference)
        if node is None:
            raise DemoSeedRefused(f"el paquete {item.reference} no existe en el proyecto")
        rows.append(ScheduleRow(
            task=f"{item.reference} · {item.activity_key}",
            start=item.required_on_site,
            activity=item.activity_key,
            node=node,
        ))
    if not rows:
        raise DemoSeedRefused("la ficha no trae ninguna actividad con fecha")
    return rows


def workbook_bytes(rows: Sequence[ScheduleRow]) -> bytes:
    """El XLSX en memoria, con la cabecera y el formato de fecha que lee el lector canónico."""

    import openpyxl

    book = openpyxl.Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.append(list(SCHEDULE_HEADER))
    for row in rows:
        sheet.append([row.task, row.start.isoformat(), row.end.isoformat(), row.duration,
                      row.activity, str(row.node)])
    buffer = io.BytesIO()
    book.save(buffer)
    book.close()
    return buffer.getvalue()


def sheet_activities(rows: Sequence[ScheduleRow]) -> dict[str, date]:
    """La fecha de cada actividad tal y como queda escrita en el documento."""

    return {row.activity: row.start for row in rows}


class DemoSeedRefused(RuntimeError):
    """El proyecto o un paquete no existen: no se inventan."""


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant-id", required=True)
    parser.add_argument("--project-id", required=True)
    parser.add_argument("--requested-by", default=str(DEMO_CONFIRMING_USER),
                        help="usuario que pide la aprobación del cronograma")
    parser.add_argument("--approved-by", default=str(DEMO_APPROVING_USER),
                        help="usuario que aprueba la línea base (otra persona)")
    parser.add_argument("--dry-run", action="store_true", help="imprime el plan y no escribe")
    parser.add_argument("--confirm", action="store_true", help="obligatorio para escribir")
    return parser


def _plan(tenant: UUID, project: UUID) -> dict[str, Any]:
    from scripts.seed_demo_epc_packages_timing import DEMO_PACKAGES

    return {
        "tenant_id": str(tenant),
        "project_id": str(project),
        "document": "cronograma sintético de Demo-EPC-01",
        "rows": [
            {
                "task": item.reference,
                "activity": item.activity_key,
                "start": item.required_on_site.isoformat(),
            }
            for item in DEMO_PACKAGES
            if item.activity_key and item.required_on_site
        ],
    }


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        tenant = UUID(str(args.tenant_id))
        project = UUID(str(args.project_id))
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({**_plan(tenant, project), "dry_run": not args.confirm}, ensure_ascii=False))
    if not args.confirm:
        if not args.dry_run:
            print("error: sin --confirm no se escribe nada", file=sys.stderr)
            return 3
        return 0
    try:
        requested_by = UUID(str(args.requested_by))
        approved_by = UUID(str(args.approved_by))
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return asyncio.run(_apply(tenant, project, requested_by, approved_by))


async def apply_schedule(
    session: Any, *, tenant: UUID, project: UUID, requested_by: UUID, approved_by: UUID,
) -> dict[str, Any]:
    """Sube el cronograma, lo aprueba y enlaza el nodo de cada paquete con su fila."""

    import hashlib
    from datetime import UTC, datetime
    from uuid import uuid4

    from sqlalchemy import text

    from scripts.seed_demo_epc_packages_timing import DEMO_PACKAGES
    from src.analysis.application.canonical_structured_wbs_links import (
        APPROVAL,
        ApproveStructuredWBSLinkService,
        ImmutableXLSXRowReader,
    )
    from src.analysis.application.structured_source_trust import (
        DecideStructuredSourceTrustService,
        ImmutableStructuredSourceVerifier,
        RequestStructuredSourceTrustService,
    )
    from src.documents.adapters.parsers.excel_file_parser import ExcelFileParser
    from src.documents.adapters.persistence.models import DocumentORM
    from src.documents.adapters.storage.factory import build_storage_service
    from src.documents.domain.models import DocumentType
    from src.health.domain.source_approval import MilestoneLink, ScheduleBaselineUse
    from src.temporal.adapters.persistence.models import DocumentRevisionORM

    scope = {"tenant": tenant, "project": project}
    if not await session.scalar(
        text("SELECT EXISTS(SELECT 1 FROM projects WHERE id = :project AND tenant_id = :tenant)"), scope
    ):
        raise DemoSeedRefused("el proyecto no existe en este tenant")
    if requested_by == approved_by:
        raise DemoSeedRefused("quien pide la aprobación y quien la da tienen que ser dos personas")
    # Los servicios de confianza exigen personas autenticadas. En la demo son usuarios
    # sintéticos, así que el sembrado les pone el identificador de sesión que les falta.
    for user_id in (requested_by, approved_by):
        await session.execute(text(
            "UPDATE public.users SET clerk_user_id = COALESCE(clerk_user_id, :clerk)"
            " WHERE id = :user"
        ), {"clerk": f"clerk-demo-epc-{user_id.hex}", "user": user_id})
    await session.commit()

    contract = await session.scalar(text(
        "SELECT id FROM public.documents"
        " WHERE tenant_id = :tenant AND project_id = :project AND document_type = 'CONTRACT'"
        " ORDER BY created_at LIMIT 1"
    ), scope)
    if contract is None:
        raise DemoSeedRefused("el proyecto no tiene contrato: el hito del cronograma se ancla a él")

    packages = await session.execute(text(
        "SELECT reference, wbs_node_id FROM procurement_packages"
        " WHERE tenant_id = :tenant AND project_id = :project"
    ), scope)
    nodes = {row.reference: row.wbs_node_id for row in packages}
    rows = schedule_rows(DEMO_PACKAGES, nodes)
    data = workbook_bytes(rows)
    digest = hashlib.sha256(data).hexdigest()

    storage = build_storage_service()
    document_id, revision_id = uuid4(), uuid4()
    key = f"synthetic/demo-epc/{project}/{revision_id}.xlsx"
    await storage.upload_bytes(data, key)
    session.add(DocumentORM(
        id=document_id, tenant_id=tenant, project_id=project,
        document_type=DocumentType.SCHEDULE, filename="cronograma-demo-epc-01.xlsx",
        file_format=".xlsx", file_hash=digest, created_by=requested_by,
    ))
    await session.flush()
    now = datetime.now(UTC).replace(tzinfo=None)
    session.add(DocumentRevisionORM(
        revision_id=revision_id, tenant_id=tenant, project_id=project, document_id=document_id,
        rev_no=1, blob_hash=digest, blob_key=key, valid_from=now, created_at=now,
    ))
    await session.commit()

    # El hito de cierre es el último del cronograma; el resto acompaña a la misma aprobación.
    ultima = rows[-1].activity
    use = ScheduleBaselineUse(
        role="schedule_baseline",
        contract_document_id=contract,
        milestones=tuple(
            MilestoneLink(
                key=row.activity, clause_code="4.1.2",
                quote_contains=f"fila {row.activity} del cronograma sintético",
                completion=row.activity == ultima,
            )
            for row in rows
        ),
    )
    verifier = ImmutableStructuredSourceVerifier(storage, ExcelFileParser())
    receipt = await RequestStructuredSourceTrustService(session, verifier).execute(
        tenant_id=tenant, document_id=document_id, revision_id=revision_id,
        actor_user_id=requested_by, idempotency_key=f"demo-schedule-request-{revision_id}",
        reason="El cronograma de la demo necesita aprobación humana", health_use=use,
    )
    await session.commit()
    await DecideStructuredSourceTrustService(session, verifier).execute(
        tenant_id=tenant, review_row_id=receipt.review_row_id, artifact_id=receipt.artifact_id,
        artifact_version=receipt.artifact_version, artifact_hash=receipt.artifact_hash,
        decision="APPROVE", actor_user_id=approved_by,
        idempotency_key=f"demo-schedule-decision-{revision_id}",
        reason="La línea base del cronograma de la demo",
    )
    await session.commit()

    reader = ImmutableXLSXRowReader(storage, ExcelFileParser())
    links: dict[str, str] = {}
    for index, row in enumerate(rows, start=2):
        link = await ApproveStructuredWBSLinkService(session, reader).execute(
            tenant_id=tenant, project_id=project, actor_user_id=requested_by, family="schedule",
            source_document_id=document_id, source_revision_id=revision_id,
            expected_blob_hash=digest, source_locator=f"Sheet!{index}",
            expected_wbs_baseline_id=await _current_baseline(session, tenant, project),
            expected_wbs_node_id=row.node, approval=APPROVAL,
            idempotency_key=f"demo-schedule-link-{row.activity}",
            reason=f"El paquete de la actividad {row.activity} se fija con esta fila",
        )
        links[row.activity] = str(link.event_id)
    await session.commit()
    return {
        "document_id": str(document_id), "revision_id": str(revision_id),
        "blob_hash": digest, "activities": {row.activity: row.start.isoformat() for row in rows},
        "links": links,
    }


async def _current_baseline(session: Any, tenant: UUID, project: UUID) -> UUID:
    from sqlalchemy import text

    value = await session.scalar(text(
        "SELECT id FROM wbs_baselines WHERE tenant_id = :tenant AND project_id = :project"
        " ORDER BY baseline_no DESC LIMIT 1"
    ), {"tenant": tenant, "project": project})
    if value is None:
        raise DemoSeedRefused("el proyecto no tiene línea base de WBS aprobada")
    return value


async def _apply(tenant: UUID, project: UUID, requested_by: UUID, approved_by: UUID) -> int:
    from src.core.database import close_db, get_session_with_tenant, init_db

    await init_db()
    try:
        async with get_session_with_tenant(tenant) as session:
            try:
                summary = await apply_schedule(
                    session, tenant=tenant, project=project,
                    requested_by=requested_by, approved_by=approved_by,
                )
            except DemoSeedRefused as exc:
                await session.rollback()
                print(f"refused: {exc}", file=sys.stderr)
                return 2
    finally:
        await close_db()
    print(json.dumps({"applied": True, **summary}, ensure_ascii=False))
    return 0
