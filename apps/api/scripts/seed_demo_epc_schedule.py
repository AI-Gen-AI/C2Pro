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

    cd apps/api
    python -m scripts.seed_demo_epc_schedule --tenant-id <UUID> --project-id <UUID> \
        --requested-by <UUID> --approved-by <UUID> --clause-code <CÓDIGO> --dry-run
    python -m scripts.seed_demo_epc_schedule --tenant-id <UUID> --project-id <UUID> \
        --requested-by <UUID> --approved-by <UUID> --clause-code <CÓDIGO> --confirm

``--clause-code`` es la cláusula de plazo del contrato que respalda los hitos. La elige quien
ejecuta el sembrado: el script no la adivina.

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

# La actividad que cierra la obra. Es la única que se marca como hito de fin: las demás fijan
# la fecha de compra de un paquete y no son un final de proyecto.
COMPLETION_ACTIVITY = "FIN-OBRA"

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
    """Las filas del cronograma: una por paquete con fecha y una de fin de obra.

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
    # El fin de obra es una fila más del cronograma, no la última compra: va al final, en la
    # fecha más tardía de la ficha, y es la única que se declara hito de cierre.
    ultima = max(rows, key=lambda row: row.start)
    rows.append(ScheduleRow(
        task="Fin de obra", start=ultima.start, activity=COMPLETION_ACTIVITY, node=ultima.node,
    ))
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
    return _without_clock(buffer.getvalue())


def _without_clock(data: bytes) -> bytes:
    """El mismo XLSX sin la hora en que se generó.

    ``openpyxl`` escribe la hora en ``docProps/core.xml`` y en cada entrada del ZIP. Con ella, la
    huella cambia en cada ejecución y el sembrado no reconocería su propio cronograma.
    """

    import re
    import zipfile

    clean = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as source, zipfile.ZipFile(clean, "w") as target:
        for name in source.namelist():
            content = source.read(name)
            if name == "docProps/core.xml":
                content = re.sub(rb"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", b"2027-01-01T00:00:00Z", content)
            entry = zipfile.ZipInfo(name, date_time=(2027, 1, 1, 0, 0, 0))
            entry.compress_type = zipfile.ZIP_DEFLATED
            target.writestr(entry, content)
    return clean.getvalue()


def sheet_activities(rows: Sequence[ScheduleRow]) -> dict[str, date]:
    """La fecha de cada actividad tal y como queda escrita en el documento."""

    return {row.activity: row.start for row in rows}


def _reader():
    """El lector canónico de filas, sobre el almacén del proyecto."""

    from src.analysis.application.canonical_structured_wbs_links import ImmutableXLSXRowReader
    from src.documents.adapters.parsers.excel_file_parser import ExcelFileParser
    from src.documents.adapters.storage.factory import build_storage_service

    return ImmutableXLSXRowReader(build_storage_service(), ExcelFileParser())


class DemoSeedRefused(RuntimeError):
    """El proyecto o un paquete no existen: no se inventan."""


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant-id", required=True)
    parser.add_argument("--project-id", required=True)
    parser.add_argument("--requested-by", required=True,
                        help="usuario del tenant que pide la aprobación del cronograma")
    parser.add_argument("--approved-by", required=True,
                        help="usuario del tenant que aprueba la línea base (otra persona)")
    parser.add_argument("--clause-code", required=True,
                        help="cláusula de plazo del contrato que respalda los hitos")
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
    if args.dry_run:
        # El camino seco gana: con --dry-run y --confirm a la vez, no se escribe nada.
        print(json.dumps({**_plan(tenant, project), "dry_run": True}, ensure_ascii=False))
        return 0
    if not args.confirm:
        print(json.dumps({**_plan(tenant, project), "dry_run": True}, ensure_ascii=False))
        print("error: sin --confirm no se escribe nada", file=sys.stderr)
        return 3
    try:
        requested_by = UUID(str(args.requested_by))
        approved_by = UUID(str(args.approved_by))
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return asyncio.run(_apply(tenant, project, requested_by, approved_by, args.clause_code))


async def apply_schedule(
    session: Any, *, tenant: UUID, project: UUID, requested_by: UUID, approved_by: UUID,
    clause_code: str,
) -> dict[str, Any]:
    """Sube el cronograma, lo aprueba y enlaza el nodo de cada paquete con su fila.

    Todo ocurre en una sola transacción: o queda el cronograma aprobado con todos sus vínculos,
    o no queda nada. Y es idempotente: si el mismo documento ya está aprobado, no hace nada.
    """

    import hashlib
    from datetime import UTC, datetime
    from uuid import uuid4

    from sqlalchemy import text

    from scripts.seed_demo_epc_packages_timing import DEMO_PACKAGES
    from src.analysis.application.canonical_structured_wbs_links import (
        APPROVAL,
        EVENTS,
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
    await _require_authenticated(session, tenant, requested_by, approved_by)

    contrato = (
        await session.execute(
            text(
                "SELECT id FROM public.documents"
                " WHERE tenant_id = :tenant AND project_id = :project AND document_type = 'contract'"
                " ORDER BY created_at LIMIT 1"
            ),
            scope,
        )
    ).scalar()
    if contrato is None:
        raise DemoSeedRefused("el proyecto no tiene contrato: el hito del cronograma se ancla a él")
    clausula = await _contract_clause(session, tenant, project, contrato, clause_code)

    paquetes = await session.execute(
        text(
            "SELECT reference, wbs_node_id FROM procurement_packages"
            " WHERE tenant_id = :tenant AND project_id = :project"
        ),
        scope,
    )
    nodes = {row.reference: row.wbs_node_id for row in paquetes}
    rows = schedule_rows(DEMO_PACKAGES, nodes)
    data = workbook_bytes(rows)
    digest = hashlib.sha256(data).hexdigest()

    # Antes de escribir nada: ¿ya está aprobado este mismo cronograma? ¿Hay otra línea base?
    existentes = (
        await session.execute(
            text(
                "SELECT v.blob_hash FROM public.document_artifacts a"
                " JOIN public.document_revisions v"
                "   ON (v.revision_id, v.document_id, v.project_id, v.tenant_id) ="
                "      (a.document_revision_id, a.document_id, a.project_id, a.tenant_id)"
                " WHERE a.tenant_id = :tenant AND a.project_id = :project"
                "   AND a.trust_state = 'trusted' AND a.lifecycle_status = 'active'"
                "   AND a.payload->'structured_source'->>'family' = 'schedule'"
                "   AND a.payload->'structured_source'->'health_use'->>'role' = 'schedule_baseline'"
            ),
            scope,
        )
    ).scalars().all()
    if digest in existentes:
        return {"already_approved": True, "blob_hash": digest, "links": {}}
    if existentes:
        raise DemoSeedRefused(
            "el proyecto ya tiene otra línea base de cronograma aprobada: repetir el sembrado"
            " dejaría los plazos sin respaldo. Revisa antes cuál es la vigente"
        )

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
    await session.flush()

    use = ScheduleBaselineUse(
        role="schedule_baseline",
        contract_document_id=contrato,
        milestones=tuple(
            MilestoneLink(
                key=row.activity,
                clause_code=clausula["code"],
                quote_contains=clausula["quote"],
                completion=row.activity == COMPLETION_ACTIVITY,
            )
            for row in rows
        ),
    )
    verifier = ImmutableStructuredSourceVerifier(storage, ExcelFileParser())
    receipt = await RequestStructuredSourceTrustService(session, verifier).execute(
        tenant_id=tenant, document_id=document_id, revision_id=revision_id,
        actor_user_id=requested_by, idempotency_key=f"demo-schedule-request-{digest}",
        reason="El cronograma de la demo necesita aprobación humana", health_use=use,
    )
    await session.flush()
    await DecideStructuredSourceTrustService(session, verifier).execute(
        tenant_id=tenant, review_row_id=receipt.review_row_id, artifact_id=receipt.artifact_id,
        artifact_version=receipt.artifact_version, artifact_hash=receipt.artifact_hash,
        decision="APPROVE", actor_user_id=approved_by,
        idempotency_key=f"demo-schedule-decision-{digest}",
        reason="La línea base del cronograma de la demo",
    )
    await session.flush()

    baseline = await _current_baseline(session, tenant, project)
    reader = ImmutableXLSXRowReader(storage, ExcelFileParser())
    links: dict[str, str] = {}
    for index, row in enumerate(rows, start=2):
        link = await ApproveStructuredWBSLinkService(session, reader).execute(
            tenant_id=tenant, project_id=project, actor_user_id=requested_by, family="schedule",
            source_document_id=document_id, source_revision_id=revision_id,
            expected_blob_hash=digest, source_locator=f"Sheet!{index}",
            expected_wbs_baseline_id=baseline, expected_wbs_node_id=row.node,
            approval=APPROVAL, idempotency_key=f"demo-schedule-link-{digest}-{row.activity}",
            reason=f"El paquete de la actividad {row.activity} se fija con esta fila",
        )
        links[row.activity] = str(link.event_id)
    # Un solo commit: si algo falla antes, no queda ni el documento ni medio cronograma.
    await session.commit()
    return {
        "document_id": str(document_id), "revision_id": str(revision_id), "blob_hash": digest,
        "link_event_type": EVENTS["schedule"],
        "activities": {row.activity: row.start.isoformat() for row in rows},
        "links": links,
    }


async def _require_authenticated(session: Any, tenant: UUID, *users: UUID) -> None:
    """Las dos personas tienen que existir en el tenant y estar autenticadas. No se inventan."""

    from sqlalchemy import text

    for user_id in users:
        row = (
            await session.execute(
                text(
                    "SELECT clerk_user_id FROM public.users"
                    " WHERE id = :user AND tenant_id = :tenant"
                ),
                {"user": user_id, "tenant": tenant},
            )
        ).first()
        if row is None:
            raise DemoSeedRefused(f"el usuario {user_id} no existe en este tenant")
        if not row.clerk_user_id:
            raise DemoSeedRefused(f"el usuario {user_id} no está autenticado (sin clerk_user_id)")


async def _contract_clause(
    session: Any, tenant: UUID, project: UUID, contract: UUID, code: str,
) -> dict[str, str]:
    """La cláusula indicada del contrato, con un fragmento literal como cita."""

    from sqlalchemy import text

    row = (
        await session.execute(
            text(
                "SELECT clause_code, full_text FROM public.clauses"
                " WHERE tenant_id = :tenant AND project_id = :project AND document_id = :contract"
                "   AND clause_code = :code AND length(btrim(full_text)) >= 5"
                " LIMIT 1"
            ),
            {"tenant": tenant, "project": project, "contract": contract, "code": code},
        )
    ).first()
    if row is None:
        raise DemoSeedRefused(
            f"el contrato del proyecto no tiene la cláusula {code} con texto: el hito necesita una"
            " cita real que contrastar"
        )
    return {"code": row.clause_code, "quote": row.full_text.strip()[:240]}


async def _current_baseline(session: Any, tenant: UUID, project: UUID) -> UUID:
    from sqlalchemy import text

    value = await session.scalar(text(
        "SELECT id FROM wbs_baselines WHERE tenant_id = :tenant AND project_id = :project"
        " ORDER BY baseline_no DESC LIMIT 1"
    ), {"tenant": tenant, "project": project})
    if value is None:
        raise DemoSeedRefused("el proyecto no tiene línea base de WBS aprobada")
    return value


async def _apply(
    tenant: UUID, project: UUID, requested_by: UUID, approved_by: UUID, clause_code: str,
) -> int:
    from src.core.database import close_db, get_session_with_tenant, init_db

    await init_db()
    try:
        async with get_session_with_tenant(tenant) as session:
            try:
                summary = await apply_schedule(
                    session, tenant=tenant, project=project,
                    requested_by=requested_by, approved_by=approved_by, clause_code=clause_code,
                )
            except DemoSeedRefused as exc:
                await session.rollback()
                print(f"refused: {exc}", file=sys.stderr)
                return 2
            except Exception as exc:  # noqa: BLE001 - los servicios fallan con sus propios tipos
                await session.rollback()
                print(f"refused: {type(exc).__name__}: {exc}", file=sys.stderr)
                return 2
    finally:
        await close_db()
    print(json.dumps({"applied": True, **summary}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
