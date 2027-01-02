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
    return asyncio.run(_apply(tenant, project))


async def _apply(tenant: UUID, project: UUID) -> int:
    """Sube, aprueba y enlaza el cronograma. Se completa en el siguiente paso del carril."""

    from scripts.seed_demo_epc_packages_timing import DEMO_PACKAGES  # noqa: F401
    from src.core.database import close_db, get_session_with_tenant, init_db

    await init_db()
    try:
        async with get_session_with_tenant(tenant) as session:
            from sqlalchemy import text

            nodes = {
                row.reference: row.node
                for row in (
                    await session.execute(
                        text(
                            "SELECT reference, wbs_node_id AS node FROM procurement_packages"
                            " WHERE tenant_id = :tenant AND project_id = :project"
                        ),
                        {"tenant": tenant, "project": project},
                    )
                )
            }
            rows = schedule_rows(DEMO_PACKAGES, nodes)
            workbook_bytes(rows)  # el documento se sube en el paso siguiente
            await session.rollback()
    finally:
        await close_db()
    print(json.dumps({"applied": False, "reason": "pendiente: subida y aprobación"}, ensure_ascii=False))
    return 2
