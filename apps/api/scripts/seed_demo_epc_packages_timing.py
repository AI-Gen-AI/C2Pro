"""Sembrado sintético de la demo Demo-EPC-01: fecha en obra, confirmación y etapas.

Escribe en los paquetes que ya existan en el proyecto (por su referencia: P-01…P-06) los
datos que necesita el calendario del plan, con los valores exactos del fichero
``04-Paquetes-compra-Demo-EPC-01.xlsx`` (versión 2) y de su ficha de datos:

* ``required_on_site``, ``timing_confirmed_by``, ``timing_confirmed_at`` y
  ``need_activity_key``.
* ``amount`` y ``amount_currency`` (solo los paquetes con pedido).
* ``route_order_evidence_origin`` y ``route_order_evidence_ref`` (los dos o ninguno).
* Una fila por etapa en ``procurement_package_route_steps``, con sus días, su origen, su
  referencia y sus predecesoras. Las cuatro etapas van siempre: las que la ficha no trae
  (aduana de un suministro nacional, inspección que no existe) se declaran con 0 días, que es
  como el plan entiende «no aplica» y puede dar «comprar antes de».

No crea paquetes ni toca la WBS: si un paquete no existe, se para y lo dice. Todo el
contenido es ficticio. Sin ``--confirm`` no escribe nada.

Uso::

    python apps/api/scripts/seed_demo_epc_packages_timing.py \
        --tenant-id <UUID> --project-id <UUID> --dry-run
    python apps/api/scripts/seed_demo_epc_packages_timing.py \
        --tenant-id <UUID> --project-id <UUID> --confirm

Códigos de salida: 0 correcto (o simulación), 1 argumentos o datos inválidos, 2 el
proyecto o algún paquete no existe.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID, uuid4

from src.procurement.domain.package_deadlines import (
    BuyBy,
    FulfillmentStage,
    NotApplicable,
    OnSiteDate,
    ProcurementDuration,
    ProcurementTimingOrigin,
    TimingEvidence,
)
from src.procurement.domain.plan_buy_by import SupplyPath, supply_buy_by

# La ficha de la demo trae nombres, no identificadores. Este es el usuario sintético al que
# se atribuyen las confirmaciones de fecha; se puede sustituir con --confirmed-by.
DEMO_CONFIRMING_USER = UUID("00000000-0000-4000-8000-0000000d3e01")

# El ciclo de compra del proyecto (D4). Es un valor por defecto del proyecto, no una
# confirmación sobre este paquete, y el plan lo pone delante de la cadena.
PURCHASE_CYCLE_DAYS = 15

STAGES = ("fabrication", "transport", "inspection_or_fat", "customs")
ORIGINS = ("approved_source", "user_confirmed", "supplier_confirmed", "c2pro_estimate")


@dataclass(frozen=True, slots=True)
class Stage:
    stage: str
    days: int
    origin: str
    reference: str
    predecessors: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.stage not in STAGES:
            raise ValueError(f"etapa no admitida: {self.stage}")
        if self.origin not in ORIGINS:
            raise ValueError(f"origen no admitido: {self.origin}")
        if type(self.days) is not int or self.days < 0:
            raise ValueError("los días de una etapa son enteros no negativos")
        if not self.reference.strip():
            raise ValueError("una etapa requiere referencia")


@dataclass(frozen=True, slots=True)
class DemoPackage:
    reference: str
    required_on_site: date | None
    confirmed_at: date | None
    activity_key: str | None
    amount: str | None
    currency: str
    order_origin: str | None
    order_reference: str | None
    stages: tuple[Stage, ...]

    def __post_init__(self) -> None:
        if (self.order_origin is None) != (self.order_reference is None):
            raise ValueError(f"{self.reference}: origen y referencia de la evidencia van juntos")
        if self.order_origin is not None and self.order_origin not in ORIGINS:
            raise ValueError(f"{self.reference}: origen de evidencia no admitido")
        if (self.required_on_site is None) != (self.confirmed_at is None):
            raise ValueError(f"{self.reference}: fecha en obra y confirmación van juntas")

    @property
    def buy_by(self) -> BuyBy:
        """«Comprar antes de» con la misma regla que el plan: `supply_buy_by` y el ciclo del proyecto.

        Nada de sumas propias: la cadena más larga la calcula el dominio, y la evidencia del
        orden es la que trae la ficha, no una confirmación de usuario inventada.
        """

        if not self.stages:
            return BuyBy()
        leading = next((stage for stage in self.stages if stage.days > 0), None)
        if leading is None:
            raise ValueError(f"{self.reference}: la ficha no trae ninguna etapa con días")
        stages = {
            FulfillmentStage(stage.stage): (
                NotApplicable(TimingEvidence(ProcurementTimingOrigin(stage.origin), stage.reference))
                if stage.days == 0
                else ProcurementDuration(
                    stage.days, TimingEvidence(ProcurementTimingOrigin(stage.origin), stage.reference),
                )
            )
            for stage in self.stages
        }
        return supply_buy_by(SupplyPath(
            needed_on_site=(
                OnSiteDate(
                    self.required_on_site,
                    TimingEvidence(
                        ProcurementTimingOrigin(leading.origin),
                        f"{self.reference}: ficha Demo-EPC-01 v2, fecha en obra",
                    ),
                )
                if self.required_on_site is not None
                else None
            ),
            purchase_cycle=ProcurementDuration(
                PURCHASE_CYCLE_DAYS,
                TimingEvidence(ProcurementTimingOrigin.PROJECT_DEFAULT, "purchase-cycle-days"),
            ),
            predecessors={
                stage.stage: tuple(stage.predecessors) for stage in self.stages
            },
            order_evidence=TimingEvidence(
                ProcurementTimingOrigin(leading.origin), leading.reference,
            ),
            **{
                name: stages[FulfillmentStage(name)]
                for name in ("fabrication", "inspection_or_fat", "transport", "customs")
                if FulfillmentStage(name) in stages
            },
        ))

    @property
    def lead_days(self) -> int | None:
        return self.buy_by.lead_days

    @property
    def purchase_limit(self) -> date | None:
        limit = self.buy_by.limit
        return limit.value if limit is not None else None

    @property
    def limit_is_estimate(self) -> bool:
        limit = self.buy_by.limit
        return bool(limit is not None and limit.is_estimate)


def _stage(stage: str, days: int, origin: str, reference: str, *predecessors: str) -> Stage:
    return Stage(stage, days, origin, reference, tuple(predecessors))


# Valores de 04-Paquetes-compra-Demo-EPC-01 (ficha v3) y de su hoja «Etapas». Las fechas en
# obra de P-02 y P-03 se movieron para que la demo cubra las cinco situaciones con el ciclo de
# compra de 15 días; el resto de días y etapas son los de la ficha.
DEMO_PACKAGES: tuple[DemoPackage, ...] = (
    DemoPackage(
        "P-01", date(2027, 3, 16), date(2026, 11, 10), "A6", "3600000", "EUR",
        "approved_source", "Pedido PF-2026-0142",
        (
            _stage("fabrication", 85, "approved_source", "Pedido PF-2026-0142, condición de entrega FCA"),
            _stage("inspection_or_fat", 5, "approved_source", "Acta FAT PF-2026-0142-FAT", "fabrication"),
            _stage("transport", 30, "approved_source", "Pedido PF-2026-0142, cláusula de transporte", "inspection_or_fat"),
            # Suministro nacional: no hay despacho de aduana. Se guarda como etapa de 0 días
            # para que el recorrido esté completo y el plan pueda dar «comprar antes de».
            _stage("customs", 0, "approved_source", "No aplica: suministro nacional, sin despacho de aduana", "transport"),

        ),
    ),
    DemoPackage(
        # Estimado y «A tiempo»: el límite cae lejos del corte, así que la demo enseña un
        # paquete estimado que no corre prisa (y aun así va marcado como estimado).
        "P-02", date(2027, 6, 15), date(2026, 11, 18), "A9", None, "EUR",
        "c2pro_estimate", "Estimación C2Pro a partir del catálogo del fabricante",
        (
            _stage("fabrication", 60, "c2pro_estimate", "Estimación C2Pro a partir del catálogo del fabricante"),
            _stage("inspection_or_fat", 5, "c2pro_estimate", "Estimación C2Pro a partir del catálogo del fabricante", "fabrication"),
            _stage("transport", 25, "c2pro_estimate", "Estimación C2Pro a partir del catálogo del fabricante", "inspection_or_fat"),
            # Suministro nacional: no hay despacho de aduana. Se guarda como etapa de 0 días
            # para que el recorrido esté completo y el plan pueda dar «comprar antes de».
            _stage("customs", 0, "c2pro_estimate", "No aplica: suministro nacional, sin despacho de aduana", "transport"),

        ),
    ),
    DemoPackage(
        # «Justo»: a diez días del límite, dentro de la ventana del 25 % de su plazo (15 días).
        "P-03", date(2027, 3, 10), date(2026, 11, 18), "A5", None, "EUR",
        "supplier_confirmed", "Acta de adjudicación AD-2026-011",
        (
            _stage("fabrication", 30, "supplier_confirmed", "Acta de adjudicación AD-2026-011, plazo de fabricación"),
            # La ficha no trae inspección ni FAT para este paquete: se declara «no aplica» en vez
            # de dejarlo en blanco, que es lo que deja al plan sin plazo.
            _stage("inspection_or_fat", 0, "supplier_confirmed", "No aplica: la ficha no prevé inspección ni FAT"),

            _stage("transport", 15, "supplier_confirmed", "Acta de adjudicación AD-2026-011, entrega en obra", "fabrication"),
            # Suministro nacional: no hay despacho de aduana. Se guarda como etapa de 0 días
            # para que el recorrido esté completo y el plan pueda dar «comprar antes de».
            _stage("customs", 0, "supplier_confirmed", "No aplica: suministro nacional, sin despacho de aduana", "transport"),

        ),
    ),
    DemoPackage(
        "P-04", date(2027, 1, 13), date(2026, 11, 18), "A4", None, "EUR",
        "user_confirmed", "Confirmación del jefe de obra, 18/11/2026",
        (
            _stage("fabrication", 15, "user_confirmed", "Confirmación del jefe de obra, 18/11/2026"),
            # La ficha no trae inspección ni FAT para este paquete: se declara «no aplica» en vez
            # de dejarlo en blanco, que es lo que deja al plan sin plazo.
            _stage("inspection_or_fat", 0, "user_confirmed", "No aplica: la ficha no prevé inspección ni FAT"),

            _stage("transport", 22, "user_confirmed", "Confirmación del jefe de obra, 18/11/2026", "fabrication"),
            # Suministro nacional: no hay despacho de aduana. Se guarda como etapa de 0 días
            # para que el recorrido esté completo y el plan pueda dar «comprar antes de».
            _stage("customs", 0, "user_confirmed", "No aplica: suministro nacional, sin despacho de aduana", "transport"),

        ),
    ),
    DemoPackage("P-05", None, None, None, None, "EUR", None, None, ()),
    DemoPackage(
        "P-06", date(2026, 12, 10), date(2026, 11, 12), "A2", "50000", "EUR",
        "user_confirmed", "Pedido SUM-2026-0087",
        (
            _stage("fabrication", 8, "user_confirmed", "Pedido SUM-2026-0087"),
            # La ficha no trae inspección ni FAT para este paquete: se declara «no aplica» en vez
            # de dejarlo en blanco, que es lo que deja al plan sin plazo.
            _stage("inspection_or_fat", 0, "user_confirmed", "No aplica: la ficha no prevé inspección ni FAT"),

            _stage("transport", 7, "user_confirmed", "Pedido SUM-2026-0087", "fabrication"),
            # Suministro nacional: no hay despacho de aduana. Se guarda como etapa de 0 días
            # para que el recorrido esté completo y el plan pueda dar «comprar antes de».
            _stage("customs", 0, "user_confirmed", "No aplica: suministro nacional, sin despacho de aduana", "transport"),

        ),
    ),
)

_UPDATE_PACKAGE = """
UPDATE public.procurement_packages
   SET required_on_site = :required_on_site,
       timing_confirmed_by = :confirmed_by,
       timing_confirmed_at = :confirmed_at,
       need_activity_key = :activity_key,
       amount = :amount,
       amount_currency = :currency,
       route_order_evidence_origin = :order_origin,
       route_order_evidence_ref = :order_reference,
       need_activity_link_event_id = :link_event,
       need_activity_locator = :locator
 WHERE tenant_id = :tenant AND project_id = :project AND reference = :reference
RETURNING id, wbs_node_id
"""

# El vínculo aprobado de ese nodo: lo crea el sembrado del cronograma con los servicios de
# producción. Aquí sólo se lee; un evento escrito a mano no acredita nada.
_APPROVED_LINKS = """
SELECT le.event_id
  FROM public.project_events le
 WHERE le.tenant_id = :tenant AND le.project_id = :project
   AND le.event_type = :link_event_type
   AND le.source_revision_id IS NOT NULL
   AND (le.payload->>'wbs_node_id')::uuid = :node
 ORDER BY le.occurred_at DESC
"""

_UPSERT_STAGE = """
INSERT INTO public.procurement_package_route_steps
    (id, tenant_id, project_id, package_id, stage, calendar_days, evidence_origin, evidence_ref,
     predecessors, recorded_at, recorded_by)
VALUES (:id, :tenant, :project, :package, :stage, :days, :origin, :reference, :predecessors, now(), :recorded_by)
ON CONFLICT (tenant_id, project_id, package_id, stage)
DO UPDATE SET calendar_days = EXCLUDED.calendar_days,
              evidence_origin = EXCLUDED.evidence_origin,
              evidence_ref = EXCLUDED.evidence_ref,
              predecessors = EXCLUDED.predecessors,
              recorded_at = now(),
              recorded_by = EXCLUDED.recorded_by
"""


class DemoSeedRefused(RuntimeError):
    """El proyecto o un paquete no existen: no se inventan."""


def plan() -> list[dict[str, Any]]:
    return [
        {
            "reference": item.reference,
            "required_on_site": item.required_on_site.isoformat() if item.required_on_site else None,
            "confirmed_at": (
                datetime.combine(item.confirmed_at, datetime.min.time(), tzinfo=UTC).isoformat()
                if item.confirmed_at
                else None
            ),
            "activity_key": item.activity_key,
            "amount": item.amount,
            "currency": item.currency,
            "order_origin": item.order_origin,
            "order_reference": item.order_reference,
            "lead_days": item.lead_days,
            "purchase_limit": item.purchase_limit.isoformat() if item.purchase_limit else None,
            "limit_is_estimate": item.limit_is_estimate,
            "stages": [
                {
                    "stage": stage.stage,
                    "days": stage.days,
                    "origin": stage.origin,
                    "reference": stage.reference,
                    "predecessors": list(stage.predecessors),
                }
                for stage in item.stages
            ],
        }
        for item in DEMO_PACKAGES
    ]


async def _link_for_activity(
    session: Any, *, tenant: UUID, project: UUID, node: UUID, activity: str, expected: date,
) -> tuple[UUID, str]:
    """El vínculo de ESE paquete, no el último del nodo.

    Dos paquetes pueden colgar del mismo nodo, y entonces hay varios vínculos con la misma
    línea base. Se elige el que resuelve a la actividad de la ficha y a su fecha, y se devuelve
    también el localizador de la fila, que es lo que la pantalla necesita para confirmar.
    """

    from sqlalchemy import text

    from scripts.seed_demo_epc_schedule import _reader
    from src.analysis.application.canonical_structured_wbs_links import EVENTS
    from src.procurement.adapters.persistence.approved_need_date import (
        ApprovedNeedDate,
        resolve_linked_approved_need_date,
    )

    links = (
        await session.execute(
            text(_APPROVED_LINKS),
            {"tenant": tenant, "project": project, "node": node, "link_event_type": EVENTS["schedule"]},
        )
    ).scalars().all()
    if not links:
        raise DemoSeedRefused(
            "el paquete no tiene vínculo con un cronograma aprobado: ejecuta antes "
            "scripts/seed_demo_epc_schedule.py"
        )
    reader = _reader()
    for link in links:
        result = await resolve_linked_approved_need_date(
            session, reader=reader, tenant_id=tenant, project_id=project, wbs_node_id=node,
            link_event_id=link, cutoff=datetime.now(UTC),
        )
        if isinstance(result, ApprovedNeedDate) and result.milestone_key == activity:
            if result.value != expected:
                raise DemoSeedRefused(
                    f"el cronograma aprobado dice {result.value.isoformat()} para {activity} y la"
                    f" ficha {expected.isoformat()}"
                )
            return link, result.row_locator
    raise DemoSeedRefused(
        f"ningún vínculo aprobado del nodo resuelve a la actividad {activity}: el cronograma no"
        " tiene esa fila"
    )


async def apply_plan(
    session: Any, *, tenant: UUID, project: UUID, confirmed_by: UUID,
    linked_date: Any = None,
) -> dict[str, Any]:
    """Escribe el plazo de cada paquete sobre el vínculo aprobado del cronograma.

    ``linked_date`` sólo existe para las pruebas: por defecto la fecha se resuelve con el mismo
    servicio que usa la API, leyendo el documento aprobado.
    """

    from sqlalchemy import text

    resolve_date = linked_date or _link_for_activity

    scope = {"tenant": tenant, "project": project}
    if not await session.scalar(
        text("SELECT EXISTS(SELECT 1 FROM projects WHERE id = :project AND tenant_id = :tenant)"), scope
    ):
        raise DemoSeedRefused("el proyecto no existe en este tenant")
    updated: list[str] = []
    stages = 0
    for item in DEMO_PACKAGES:
        # El plazo de este paquete sale del vínculo con el cronograma aprobado, no de un evento
        # escrito a mano: si no hay vínculo, o la fecha no coincide con la ficha, se para.
        link = locator = None
        if item.activity_key is not None and item.required_on_site is not None:
            node = await session.scalar(
                text(
                    "SELECT wbs_node_id FROM procurement_packages"
                    " WHERE tenant_id = :tenant AND project_id = :project AND reference = :reference"
                ),
                {**scope, "reference": item.reference},
            )
            if node is None:
                raise DemoSeedRefused(f"el paquete {item.reference} no existe en el proyecto")
            link, locator = await resolve_date(
                session, tenant=tenant, project=project, node=node,
                activity=item.activity_key, expected=item.required_on_site,
            )
        row = (
            await session.execute(
                text(_UPDATE_PACKAGE),
                {
                    **scope,
                    "reference": item.reference,
                    "required_on_site": item.required_on_site,
                    "confirmed_by": confirmed_by if item.confirmed_at else None,
                    "confirmed_at": (
                        datetime.combine(item.confirmed_at, datetime.min.time(), tzinfo=UTC)
                        if item.confirmed_at
                        else None
                    ),
                    "activity_key": item.activity_key,
                    "amount": item.amount,
                    "currency": item.currency,
                    "order_origin": item.order_origin,
                    "order_reference": item.order_reference,
                    "link_event": link,
                    "locator": locator,
                },
            )
        ).one_or_none()
        if row is None:
            raise DemoSeedRefused(f"el paquete {item.reference} no existe en el proyecto")
        package_id = row.id
        for stage in item.stages:
            await session.execute(
                text(_UPSERT_STAGE),
                {
                    **scope,
                    "id": uuid4(),
                    "package": package_id,
                    "stage": stage.stage,
                    "days": stage.days,
                    "origin": stage.origin,
                    "reference": stage.reference,
                    "predecessors": list(stage.predecessors),
                    "recorded_by": confirmed_by,
                },
            )
            stages += 1
        updated.append(item.reference)
    return {"packages": updated, "stages": stages}


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant-id", required=True)
    parser.add_argument("--project-id", required=True)
    parser.add_argument("--confirmed-by", default=str(DEMO_CONFIRMING_USER),
                        help="usuario sintético al que se atribuyen las confirmaciones")
    parser.add_argument("--dry-run", action="store_true", help="imprime el plan y no escribe")
    parser.add_argument("--confirm", action="store_true", help="obligatorio para escribir")
    return parser


async def _run(args: argparse.Namespace) -> int:
    tenant = UUID(str(args.tenant_id))
    project = UUID(str(args.project_id))
    if args.dry_run or not args.confirm:
        print(json.dumps({"dry_run": True, "project_id": str(project), "packages": plan()}, ensure_ascii=False))
        if not args.dry_run:
            print("error: sin --confirm no se escribe nada", file=sys.stderr)
            return 3
        return 0

    from src.core.database import close_db, get_session_with_tenant, init_db

    await init_db()
    try:
        async with get_session_with_tenant(tenant) as session:
            try:
                summary = await apply_plan(
                    session, tenant=tenant, project=project, confirmed_by=UUID(str(args.confirmed_by))
                )
            except DemoSeedRefused as exc:
                await session.rollback()
                print(f"refused: {exc}", file=sys.stderr)
                return 2
            await session.commit()
    finally:
        await close_db()
    print(json.dumps({"applied": True, **summary}, ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        return asyncio.run(_run(args))
    except (ValueError, TypeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
